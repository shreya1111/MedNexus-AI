"""tag existing documents with kind=document|report

Medical reports and knowledge-base documents share the ``documents`` table.
Newer code marks each row with ``extra_data["kind"]``. Rows created earlier are
classified here: rows with source ``medical_report`` or stored outside the
``documents`` upload folder are reports, the rest are documents.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-07 23:10:00
"""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

documents = sa.table(
    "documents",
    sa.column("id", sa.Integer),
    sa.column("file_path", sa.String),
    sa.column("extra_data", sa.JSON),
)


def _kind_for(file_path: str, extra: dict) -> str:
    if extra.get("kind") in ("report", "document"):
        return extra["kind"]
    if extra.get("source") == "medical_report":
        return "report"
    normalized = (file_path or "").replace("\\", "/")
    return "document" if "/documents/" in normalized else "report"


def upgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(sa.select(documents.c.id, documents.c.file_path, documents.c.extra_data)).all()
    for row_id, file_path, extra in rows:
        extra = dict(extra or {})
        kind = _kind_for(file_path, extra)
        if extra.get("kind") == kind:
            continue
        extra["kind"] = kind
        if kind == "report":
            extra.setdefault("source", "medical_report")
        bind.execute(documents.update().where(documents.c.id == row_id).values(extra_data=extra))


def downgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(sa.select(documents.c.id, documents.c.extra_data)).all()
    for row_id, extra in rows:
        if extra and "kind" in extra:
            extra = {k: v for k, v in extra.items() if k != "kind"}
            bind.execute(documents.update().where(documents.c.id == row_id).values(extra_data=extra))
