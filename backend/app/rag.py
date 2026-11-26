import hashlib
import json
import re
from functools import lru_cache
from pathlib import PurePosixPath
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select
import yaml
from .config import atomic_text, config
from .files import documents, file_path, read, revision
from .storage import Checkpoint, confined, locks, now, transaction


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@lru_cache(maxsize=1)
def encoder(name, device):
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(name, device=device, trust_remote_code=False)


def encode(texts, name, device):
    model = encoder(name, device)
    return model.encode(texts, normalize_embeddings=True, show_progress_bar=False).tolist()


def client(root):
    import chromadb
    from chromadb.config import Settings

    return chromadb.PersistentClient(
        path=str(confined(root, "vector_db")), settings=Settings(anonymized_telemetry=False)
    )


def chunks(key, body):
    group = key.split("/")[1]
    pieces = [body]
    if group == "events" and key.endswith((".yaml", ".yml")):
        obj = yaml.safe_load(body)
        entries = obj.get("events", []) if isinstance(obj, dict) else obj
        if isinstance(entries, list) and entries:
            pieces = [yaml.safe_dump(e, allow_unicode=True, sort_keys=False) for e in entries]
    elif group == "events":
        boundary = r"(?m)(?=^#{1,6} )" if re.search(r"(?m)^#{1,6} ", body) else r"(?m)(?=^(?:[-*] |\d+[.、] ))"
        pieces = re.split(boundary, body)
    for piece in pieces:
        block = ""
        for para in re.split(r"\n\s*\n", piece.strip()):
            if block and len(block) + len(para) + 2 > 640:
                yield block
                block = ""
            while len(para) > 640:
                yield para[:640]
                para = para[640:]
            block = (block + "\n\n" + para).strip()
        if block:
            yield block


def valid_ids(db, before=None):
    stmt = select(Checkpoint.id).where(Checkpoint.status == "valid")
    if before is not None:
        stmt = stmt.where(Checkpoint.covered_through_sequence < before)
    return set(db.scalars(stmt))


def status(root):
    path = confined(root, "vector_db", "active.json")
    if not path.exists():
        return dict(collection="", documents=0, chunks=0, indexed_at="", model="")
    return json.loads(path.read_text("utf-8"))


def rebuild(root):
    cfg = config()
    with locks[root]:
        old = status(root)
        name = "memory-" + uuid4().hex
        store = None
        try:
            store = client(root)
            collection = store.create_collection(
                name=name, embedding_function=None, metadata={"hnsw:space": "cosine"}
            )
            count, sources = 0, 0
            batch = []

            def flush():
                texts = [t for t, m in batch]
                metas = [m for t, m in batch]
                vectors = encode(texts, cfg.embedding_model, cfg.embedding_device)
                collection.add(
                    ids=[m["document_id"] for m in metas],
                    documents=texts,
                    metadatas=metas,
                    embeddings=vectors,
                )
                batch.clear()

            with transaction(root) as db:
                valid = valid_ids(db)
                records = list(documents(db, root, valid))
            for key, meta, body, hashed in records:
                if not key.startswith("memory/"):
                    continue
                found = False
                for i, chunk in enumerate(chunks(key, body)):
                    found = True
                    metadata = dict(
                        source_file=key,
                        document_type=key.split("/")[1],
                        entity_name=str(meta.get("name") or PurePosixPath(key).stem),
                        content_hash=digest(chunk),
                        file_hash=hashed,
                        source_checkpoint=str(meta.get("source_checkpoint") or ""),
                        document_id=digest(f"{key}/{i}/{hashed}"),
                    )
                    batch.append((chunk, metadata))
                    count += 1
                    if len(batch) == 64:
                        flush()
                sources += int(found)
            if batch:
                flush()
            if collection.count() != count:
                raise ValueError("incomplete collection")
            manifest = dict(
                collection=name,
                documents=sources,
                chunks=count,
                indexed_at=now(),
                model=cfg.embedding_model,
            )
            atomic_text(
                confined(root, "vector_db", "active.json"), json.dumps(manifest, ensure_ascii=False)
            )
        except Exception as exc:
            if store is not None:
                discard(store, name)
            if isinstance(exc, HTTPException):
                raise
            raise HTTPException(
                503, "索引构建失败，请检查 Embedding 模型、依赖和磁盘空间。可继续使用原索引"
            ) from None
        if old["collection"]:
            discard(store, old["collection"])
        return manifest


def discard(store, name):
    try:
        store.delete_collection(name)
    except Exception:
        # The manifest is authoritative. An unused collection is safe to retain.
        pass


def search(db, root, query, valid, document_type=None, limit=5, before=None):
    with locks[root]:
        state = status(root)
        if not state["chunks"]:
            return []
        try:
            collection = client(root).get_collection(state["collection"], embedding_function=None)
            options = {"where": {"document_type": document_type}} if document_type else {}
            vector = encode([query], state["model"], config().embedding_device)
            result = collection.query(
                query_embeddings=vector,
                n_results=min(state["chunks"], limit * 4),
                include=["documents", "metadatas", "distances"],
                **options,
            )
        except Exception:
            raise HTTPException(503, "检索失败，请检查活动索引对应的本地模型或手动重建索引") from None
        hits, hashes = [], {}
        for body, meta, distance in zip(
            result["documents"][0], result["metadatas"][0], result["distances"][0]
        ):
            key = meta["source_file"]
            if meta["source_checkpoint"] and meta["source_checkpoint"] not in valid:
                continue
            if key not in hashes:
                hashes[key] = None
                if file_path(root, key).is_file():
                    content = read(root, key)
                    row = None if meta["source_checkpoint"] else revision(db, key, content)
                    if not row or (not row.stale and (before is None or row.through_sequence < before)):
                        hashes[key] = digest(content)
            if hashes[key] == meta["file_hash"]:
                hits.append({**meta, "text": body, "distance": distance})
            if len(hits) == limit:
                break
        return hits
