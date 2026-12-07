"""Page transcriptions: a scanned past-paper page's text, read by a vision model (ADR 0034).

page_transcriptions: keyed by (material_id, page_number); composite FKs to materials through
(material_id, user_id) and (material_id, module_id), ON DELETE CASCADE. Deliberately no FK to
material_pages: re-extraction replaces a material's pages and would cascade away
transcriptions that cost AI calls. text is stored after redaction and scrub_text; model and
prompt_version say what read it. page_number >= 1.

jobs: a unique index on (payload ->> 'material_id') for transcribe_pages jobs that are queued
or running, so a paper has at most one pending transcription (a second request is a 409).

Down drops the index and the table.

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "page_transcriptions",
        sa.Column("material_id", sa.Uuid(), primary_key=True),
        sa.Column("page_number", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("module_id", sa.Uuid(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("model", sa.String(120), nullable=True),
        sa.Column("prompt_version", sa.SmallInteger(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["material_id", "user_id"], ["materials.id", "materials.user_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["material_id", "module_id"],
            ["materials.id", "materials.module_id"],
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("page_number >= 1", name="ck_page_transcriptions_page_number"),
    )
    op.create_index(
        "uq_jobs_one_pending_transcription",
        "jobs",
        [sa.text("(payload ->> 'material_id')")],
        unique=True,
        postgresql_where=sa.text("kind = 'transcribe_pages' AND status IN ('queued', 'running')"),
    )


def downgrade() -> None:
    op.drop_index("uq_jobs_one_pending_transcription", table_name="jobs")
    op.drop_table("page_transcriptions")
