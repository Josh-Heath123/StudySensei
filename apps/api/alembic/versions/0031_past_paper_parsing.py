"""Past-paper parsing: what the last parse said, and one pending parse per paper (ADR 0037).

past_papers gains:
- parse_error TEXT: why the last parse failed, in words safe to show;
- parse_model VARCHAR(120): the segmenter's and the classifier's route keys, "seg; cls";
- ai_total NUMERIC(5,1): the total the model read off the paper, shown beside printed_total and
  never copied into it.

jobs: a unique index on (payload ->> 'material_id') for parse_paper jobs that are queued or
running, so a paper has at most one pending parse (a second request is a 409).

Down drops the index and the three columns.

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("past_papers", sa.Column("parse_error", sa.Text(), nullable=True))
    op.add_column("past_papers", sa.Column("parse_model", sa.String(120), nullable=True))
    op.add_column("past_papers", sa.Column("ai_total", sa.Numeric(5, 1), nullable=True))
    op.create_index(
        "uq_jobs_one_pending_parse",
        "jobs",
        [sa.text("(payload ->> 'material_id')")],
        unique=True,
        postgresql_where=sa.text("kind = 'parse_paper' AND status IN ('queued', 'running')"),
    )


def downgrade() -> None:
    op.drop_index("uq_jobs_one_pending_parse", table_name="jobs")
    op.drop_column("past_papers", "ai_total")
    op.drop_column("past_papers", "parse_model")
    op.drop_column("past_papers", "parse_error")
