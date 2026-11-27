import hashlib
import json
import re
from functools import lru_cache
from pathlib import PurePosixPath
from uuid import uuid4
from typing import Literal
from pydantic import BaseModel, Field, model_validator

from fastapi import HTTPException
from sqlalchemy import select
import yaml
from .config import atomic_text, config
from .files import MEMORY_LINE, documents, file_path, parse, read, revision
from .storage import Checkpoint, confined, locks, now, transaction


ENTITY_FIELDS = {
    "characters": "character_names",
    "organizations": "organization_names",
    "locations": "location_names",
    "event_type": "event_type",
}


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@lru_cache(maxsize=1)
def encoder(name, device):
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(name, device=device, trust_remote_code=False)


def encode(texts, name, device):
    model = encoder(name, device)
    return model.encode(texts, normalize_embeddings=True, show_progress_bar=False).tolist()


def embed(texts, cfg):
    import httpx
    import math
    from .providers import failure

    try:
        if cfg.embedding_provider == "ollama":
            res = httpx.post(
                str(cfg.ollama_base_url).rstrip("/") + "/api/embed",
                json={"model": cfg.embedding_model, "input": texts},
                trust_env=cfg.ollama_base_url.host
                not in {"localhost", "127.0.0.1", "::1", "[::1]"},
                timeout=120,
            )
            res.raise_for_status()
            vectors = res.json()["embeddings"]
        else:
            vectors = encode(texts, cfg.embedding_model, cfg.embedding_device)
        if len(vectors) != len(texts) or not vectors:
            raise ValueError("向量数量不匹配")
        result = []
        for vector in vectors:
            norm = math.hypot(*vector)
            if not norm or not math.isfinite(norm) or len(vector) != len(vectors[0]):
                raise ValueError("无效的向量维度或数值")
            result.append([v / norm for v in vector])
        return result
    except Exception as exc:
        raise failure(cfg.embedding_provider, exc, cfg, 503) from None


def client(root):
    import chromadb
    from chromadb.config import Settings

    return chromadb.PersistentClient(
        path=str(confined(root, "vector_db")), settings=Settings(anonymized_telemetry=False)
    )


EntityField = Literal["characters", "organizations", "locations", "event_type"]


class RagSettings(BaseModel):
    chunk_size: int = Field(640, ge=1, le=16000)
    overlap: int = Field(0, ge=0)
    strategy: Literal["event-aware", "paragraph", "fixed", "heading"] = "event-aware"
    batch_size: int = Field(64, ge=1, le=256)
    top_k: int = Field(5, ge=1, le=100)
    candidate_k: int = Field(20, ge=1, le=500)
    max_distance: float | None = Field(None, ge=0, le=2)
    document_type: Literal["events", "summaries"] | None = None
    entity_field: EntityField | None = None
    entity: str = Field("", max_length=200)

    @model_validator(mode="after")
    def check_limits(self):
        if self.overlap >= self.chunk_size or self.top_k > self.candidate_k:
            raise ValueError("Overlap 必须小于 Chunk Size，Candidate-K 必须至少等于 Top-K")
        return self

    def version(self):
        return digest(f"history-v5/{self.chunk_size}/{self.overlap}/{self.strategy}")


def preferences(root):
    path = confined(root, "rag-settings.json")
    return (
        RagSettings.model_validate_json(path.read_text("utf-8")) if path.exists() else RagSettings()
    )


def memory_parts(line, match, size):
    if len(line) <= size:
        yield line
        return
    prefix = line[: match.start(2)]
    part = ""
    for sentence in re.split(r"(?<=[。！？!?])|(?<=\.)(?=\s)", match[2]):
        if part and sentence and len(prefix + part + sentence) > size:
            yield prefix + part
            part = ""
        part += sentence
    if part:
        yield prefix + part


def chunk_records(key, body, prefs, offset=0, warnings=None):
    lines = [(n, line) for n, line in enumerate(body.splitlines(), offset + 1) if line.strip()]
    if any(MEMORY_LINE.fullmatch(line) for _, line in lines):
        for n, line in lines:
            match = MEMORY_LINE.fullmatch(line)
            if match:
                parts = memory_parts(line, match, prefs.chunk_size)
            else:
                if warnings is not None:
                    warnings.append(f"{key}:{n} 记忆格式无效，使用旧格式切块")
                parts = split_piece(line, prefs)
            for part, text in enumerate(parts):
                yield text, dict(
                    memory_type=match[1] if match else "",
                    line_index=n,
                    memory_id=digest(f"{key}/{n}/{line}"),
                    part_index=part,
                )
    else:
        if warnings is not None and lines:
            warnings.append(f"{key} 使用旧格式切块")
            for n, line in lines:
                if line.lstrip().startswith("- ["):
                    warnings.append(f"{key}:{n} 非标准记忆行，已按旧格式处理")
        for i, (text, n) in enumerate(legacy_chunks(key, body, prefs, offset)):
            yield text, dict(
                memory_type="", line_index=n, memory_id=digest(f"{key}/{i}/{text}"), part_index=0
            )


def chunks(key, body, prefs=None):
    for text, _ in chunk_records(key, body, prefs or RagSettings()):
        yield text


def legacy_chunks(key, body, prefs, offset):
    yaml_lines = []
    group = key.split("/")[1]
    pieces = [body]
    if (
        prefs.strategy == "event-aware"
        and group == "events"
        and key.lower().endswith((".yaml", ".yml"))
    ):
        obj = yaml.safe_load(body)
        entries = obj.get("events", []) if isinstance(obj, dict) else obj
        if isinstance(entries, list) and entries:
            node = yaml.compose(body)
            if isinstance(node, yaml.MappingNode):
                node = next((v for k, v in node.value if k.value == "events"), None)
            yaml_lines = ([item.start_mark.line + offset + 1 for item in node.value]
                          if isinstance(node, yaml.SequenceNode) else [offset + 1] * len(entries))
            pieces = [yaml.safe_dump(e, allow_unicode=True, sort_keys=False) for e in entries]
    elif prefs.strategy == "event-aware" and group == "events":
        boundary = (
            r"(?m)(?=^#{1,6} )"
            if re.search(r"(?m)^#{1,6} ", body)
            else r"(?m)(?=^(?:[-*] |\d+[.、] ))"
        )
        pieces = re.split(boundary, body)
    elif prefs.strategy == "heading":
        pieces = re.split(r"(?m)(?=^#{1,6} )", body)
    line = offset + 1
    for i, piece in enumerate(pieces):
        start = previous = 0
        chunk_line = line
        for chunk in split_piece(piece, prefs):
            if yaml_lines:
                yield chunk, yaml_lines[i]
            else:
                position = piece.index(chunk, start)
                chunk_line += piece.count("\n", previous, position)
                previous = position
                yield chunk, chunk_line
                start = position + max(1, len(chunk) - prefs.overlap)
        line += piece.count("\n")


def split_piece(piece, prefs):
    remaining = piece.strip()
    while remaining:
        end = min(len(remaining), prefs.chunk_size)
        if end < len(remaining) and prefs.strategy != "fixed":
            boundaries = list(re.finditer(r"\n\s*\n", remaining[: end + 1]))
            if boundaries and boundaries[-1].start() > prefs.overlap:
                end = boundaries[-1].start()
        yield remaining[:end]
        if end == len(remaining):
            break
        remaining = remaining[end - prefs.overlap :]
        if prefs.strategy != "fixed" and not prefs.overlap:
            remaining = remaining.lstrip()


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
        prefs = preferences(root)
        name = "memory-" + uuid4().hex
        store = None
        try:
            store = client(root)
            collection = store.create_collection(
                name=name, embedding_function=None, metadata={"hnsw:space": "cosine"}
            )
            count, sources = 0, 0
            batch = []
            warnings = []
            dimension = 0

            def flush():
                nonlocal dimension
                texts = [t for t, m in batch]
                metas = [m for t, m in batch]
                inputs = [
                    " ".join(
                        [
                            m["entity_name"],
                            *(m[k] for k in ENTITY_FIELDS.values()),
                            m["memory_type"],
                            t,
                        ]
                    )
                    for t, m in batch
                ]
                vectors = embed(inputs, cfg)
                if dimension and len(vectors[0]) != dimension:
                    raise ValueError("Embedding 维度发生变化")
                dimension = len(vectors[0])
                collection.add(
                    ids=[m["document_id"] for m in metas],
                    documents=texts,
                    metadatas=metas,
                    embeddings=vectors,
                )
                batch.clear()

            with transaction(root) as db:
                valid = valid_ids(db)
                records = list(
                    documents(
                        db,
                        root,
                        valid,
                        prefixes=("memory/events/", "memory/summaries/"),
                        full_text=True,
                    )
                )
            for key, meta, content, hashed in records:
                _, body = parse(key, content)
                offset = content.count("\n", 0, len(content) - len(body))
                if not key.startswith("memory/"):
                    continue
                found = False
                for i, (chunk, fields) in enumerate(
                    chunk_records(key, body, prefs, offset, warnings)
                ):
                    found = True
                    metadata = dict(
                        source_file=key,
                        document_type=key.split("/")[1],
                        entity_name=str(meta.get("name") or PurePosixPath(key).stem),
                        content_hash=digest(chunk),
                        chunking_version=prefs.version(),
                        file_hash=hashed,
                        source_checkpoint=str(meta.get("source_checkpoint") or ""),
                        document_id=digest(f"{key}/{i}/{hashed}"),
                    )
                    metadata.update(fields, chunk_index=i)
                    if type(meta.get("story_sequence")) is int:
                        metadata["story_sequence"] = meta["story_sequence"]
                    for field, target in ENTITY_FIELDS.items():
                        values = meta.get(field, [])
                        if isinstance(values, str):
                            values = [values]
                        if not isinstance(values, list) or not all(
                            isinstance(v, str) for v in values
                        ):
                            raise HTTPException(422, f"{key} 的 {field} 必须是名称列表")
                        metadata[target] = json.dumps(values, ensure_ascii=False)
                        for value in values:
                            metadata["entity_" + digest(value)] = True
                            metadata["entity_" + digest(field + "/" + value)] = True
                    batch.append((chunk, metadata))
                    count += 1
                    if len(batch) == prefs.batch_size:
                        flush()
                sources += int(found)
            if batch:
                flush()
            if collection.count() != count:
                raise ValueError("incomplete collection")
            if count:
                probe = collection.get(limit=1, include=["embeddings", "metadatas"])
                if len(probe["ids"]) != 1 or len(probe["embeddings"][0]) != dimension:
                    raise ValueError("索引维度校验失败")
            manifest = dict(
                collection=name,
                documents=sources,
                warnings=warnings,
                chunks=count,
                indexed_at=now(),
                model=cfg.embedding_model,
                provider=cfg.embedding_provider,
                dimension=dimension,
                chunking_version=prefs.version(),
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


def search(
    db,
    root,
    query,
    valid,
    document_type=None,
    limit=None,
    before=None,
    entity=None,
    report=None,
    entity_field=None,
    candidates_only=False,
):
    with locks[root]:
        state = status(root)
        prefs = preferences(root)
        cfg = config()
        limit = limit or prefs.top_k
        document_type = document_type or prefs.document_type
        entity = entity if entity is not None else prefs.entity
        entity_field = entity_field or prefs.entity_field
        if not state["chunks"]:
            return []
        if not compatible(state, cfg, prefs):
            raise HTTPException(409, "活动索引配置已变更，请重建索引")
        try:
            collection = client(root).get_collection(state["collection"], embedding_function=None)
            conditions = []
            if document_type:
                conditions.append({"document_type": document_type})
            if entity:
                lookup = entity_field + "/" + entity if entity_field else entity
                conditions.append({"entity_" + digest(lookup): True})
            options = {}
            if conditions:
                options["where"] = conditions[0] if len(conditions) == 1 else {"$and": conditions}
            vector = embed([query], cfg)
            if len(vector[0]) != state["dimension"]:
                raise HTTPException(409, "Embedding 维度已变更，请重建索引")
            if report is not None:
                report["embedded"] = True
            result = collection.query(
                query_embeddings=vector,
                n_results=min(state["chunks"], max(prefs.candidate_k, limit)),
                include=["documents", "metadatas", "distances"],
                **options,
            )
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(
                503, "检索失败，请检查活动索引对应的本地模型或手动重建索引"
            ) from None
        hits, hashes = [], {}
        if report is not None:
            report["candidates"] = len(result["ids"][0])

        def exclude(meta, reason):
            if report is not None:
                report["excluded"].append(
                    dict(id=meta["document_id"], source=meta["source_file"], reason=reason,
                             category="检索记忆", selected=False, priority=3, required=False,
                             line_index=meta["line_index"], memory_type=meta["memory_type"])
                )

        for body, meta, distance in zip(
            result["documents"][0], result["metadatas"][0], result["distances"][0]
        ):
            key = meta["source_file"]
            if entity and not any(entity in json.loads(meta[k]) for k in ENTITY_FIELDS.values()):
                exclude(meta, "实体条件")
                continue
            if (prefs.max_distance is not None and distance > prefs.max_distance) or (
                candidates_only and prefs.max_distance is None and distance >= 1
            ):
                exclude(meta, "距离阈值")
                continue
            if meta["source_checkpoint"] and meta["source_checkpoint"] not in valid:
                exclude(meta, "时间线已失效")
                continue
            if key not in hashes:
                hashes[key] = None
                if file_path(root, key).is_file():
                    content = read(root, key)
                    row = None if meta["source_checkpoint"] else revision(db, key, content)
                    if not row or (
                        not row.stale and (before is None or row.through_sequence < before)
                    ):
                        hashes[key] = digest(content)
            if hashes[key] == meta["file_hash"]:
                hits.append({**meta, "text": body, "distance": distance})
            else:
                exclude(meta, "来源已变更、归档或失效")
        hits.sort(key=lambda h: (h["distance"], h["source_file"], h["chunk_index"]))
        return hits if candidates_only else hits[:limit]


def compatible(state, cfg, prefs):
    return (
        state.get("provider") == cfg.embedding_provider
        and state.get("model") == cfg.embedding_model
        and state.get("chunking_version") == prefs.version()
    )


def browse(root, offset, limit, source="", kind="", chunk_id=""):
    with locks[root]:
        state = status(root)
        if not state["collection"]:
            return {"items": [], "next": None}
        collection = client(root).get_collection(state["collection"], embedding_function=None)
        filters = {"where": {"document_type": kind}} if kind else {}
        if chunk_id:
            filters["ids"] = [chunk_id]
        items = []
        # Scan metadata in bounded pages. Load vectors only for the displayed rows.
        while len(items) < limit:
            page = collection.get(offset=offset, limit=64, include=["metadatas"], **filters)
            if not page["ids"]:
                offset = None
                break
            for id_, meta in zip(page["ids"], page["metadatas"]):
                offset += 1
                if source.casefold() in meta["source_file"].casefold():
                    items.append(id_)
                if len(items) == limit:
                    break
        rows = []
        if items:
            data = collection.get(ids=items, include=["documents", "metadatas", "embeddings"])
            for id_, body, meta, vec in zip(
                data["ids"], data["documents"], data["metadatas"], data["embeddings"]
            ):
                rows.append(
                    dict(
                        id=id_,
                        text=body,
                        metadata=meta,
                        dimension=len(vec),
                        vector=vec[:8].tolist(),
                    )
                )
        return {"items": rows, "next": offset}
