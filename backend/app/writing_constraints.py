from difflib import unified_diff

from fastapi import HTTPException
from sqlalchemy import func, select

from .storage import FeedbackAnalysis, WritingConstraintVersion, WritingExperience, now, require

MAX_MARKDOWN = 100_000


def current(db):
    return db.scalar(select(WritingConstraintVersion).where(WritingConstraintVersion.active))


def require_base(db, expected_id):
    base = current(db)
    if (base.id if base else None) != expected_id:
        raise HTTPException(409, "现行写作约束已变更，请刷新后重试")
    return base


def publish(db, base, markdown, source, restored_from_id=None):
    # Call inside an immediate transaction after checking the expected base.
    number = db.scalar(select(func.max(WritingConstraintVersion.version))) or 0
    if base:
        base.active = False
        db.flush()
    row = WritingConstraintVersion(
        version=number + 1, markdown=markdown, source=source,
        active=True, restored_from_id=restored_from_id,
    )
    db.add(row)
    db.flush()
    return row


def document_diff(before, after):
    # Preserve blank lines and expose changes that only affect the final newline.
    lines = unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile="当前基线", tofile="建议文档", lineterm="",
    )
    output = []
    for index, line in enumerate(lines):
        if line.endswith("\n"):
            output.append(line[:-1])
        else:
            output.append(line)
            if index >= 2 and line.startswith(("+", "-", " ")):
                output.append("\\ 无行末换行")
    return "\n".join(output)


def legacy_available(db):
    return (
        current(db) is None
        and db.scalar(select(FeedbackAnalysis.id).where(FeedbackAnalysis.source == "legacy_import").limit(1)) is None
        and db.scalar(select(WritingExperience.id).where(WritingExperience.status == "approved").limit(1)) is not None
    )


def import_legacy(db):
    if not legacy_available(db):
        raise HTTPException(409, "当前没有可整理的旧经验初稿")
    rows = list(db.scalars(select(WritingExperience).where(
        WritingExperience.status == "approved",
    ).order_by(WritingExperience.priority.desc(), WritingExperience.created_at, WritingExperience.id)))
    sections = ["# 作者写作约束"]
    for row in rows:
        parts = [f"## {row.title}", row.rule]
        if row.applicability:
            parts.append(f"适用条件：{row.applicability}")
        if row.exceptions:
            parts.append(f"例外：{row.exceptions}")
        sections.append("\n\n".join(parts))
    markdown = "\n\n".join(sections) + "\n"
    if len(markdown) > MAX_MARKDOWN:
        raise HTTPException(422, "旧经验初稿超过文档长度上限")
    row = FeedbackAnalysis(
        selection=[], diff_data={"turns": [], "legacy_experience_ids": [r.id for r in rows]},
        model_name="", status="pending", source="legacy_import",
        proposed_markdown=markdown,
    )
    db.add(row)
    db.flush()
    return row


def review(db, identifier, decision):
    row = require(db, FeedbackAnalysis, identifier)
    if row.status != "pending":
        raise HTTPException(409, "此建议已处理或没有可确认的更新")
    if decision == "confirm":
        base = require_base(db, row.base_version_id)
        markdown = row.proposal
        if markdown is None:
            raise HTTPException(409, "没有可确认的约束文档")
        row.constraint_version_id = publish(
            db, base, markdown, row.source,
        ).id
        row.status = "confirmed"
    else:
        # Rejection remains available for a proposal whose base has since changed.
        row.status = "rejected"
    row.reviewed_at = now()
    return row
