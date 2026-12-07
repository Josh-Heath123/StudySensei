"""Past papers and past questions (Phase 6 task 1, ADR 0033).

- past_papers: 1:1 with a material of kind past_paper, keyed by material_id; composite FKs to
  materials through (material_id, user_id) and (material_id, module_id), ON DELETE CASCADE.
  year (1990-2100), sitting (test_1, test_2, test_3, exam, supplementary, other),
  printed_total (> 0), excluded_pages (a SMALLINT[] of pages >= 1, default empty),
  own_submission (default false) and parse_status (not_parsed, parsing, needs_review,
  confirmed, failed; an own submission is always not_parsed).
- past_questions: a paper's marked parts; number unique per paper, a parent on the same paper
  (composite self-FK through material_id), marks >= 0, page >= 1, type, position, source
  (ai, student), status (draft, confirmed), no_good_topic.
- past_question_topics: up to three ranked topics per question, from the question's module.

Up backfills a past_papers row for every material of kind past_paper. Down drops the tables
(the questions and the paper details with them).

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SITTINGS = ("test_1", "test_2", "test_3", "exam", "supplementary", "other")
PARSE_STATUSES = ("not_parsed", "parsing", "needs_review", "confirmed", "failed")


def _in(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({quoted})"


def _created_updated() -> list[sa.Column[object]]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "past_papers",
        sa.Column("material_id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("module_id", sa.Uuid(), nullable=False),
        sa.Column("year", sa.SmallInteger(), nullable=True),
        sa.Column("sitting", sa.String(20), nullable=True),
        sa.Column("printed_total", sa.Numeric(5, 1), nullable=True),
        sa.Column(
            "excluded_pages",
            ARRAY(sa.SmallInteger()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("own_submission", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("parse_status", sa.String(20), server_default="not_parsed", nullable=False),
        *_created_updated(),
        sa.ForeignKeyConstraint(
            ["material_id", "user_id"], ["materials.id", "materials.user_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["material_id", "module_id"],
            ["materials.id", "materials.module_id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("material_id", "user_id", name="uq_past_papers_material_user"),
        sa.CheckConstraint("year BETWEEN 1990 AND 2100", name="ck_past_papers_year"),
        sa.CheckConstraint(_in("sitting", SITTINGS), name="ck_past_papers_sitting"),
        sa.CheckConstraint("printed_total > 0", name="ck_past_papers_printed_total"),
        sa.CheckConstraint("1 <= ALL(excluded_pages)", name="ck_past_papers_excluded_pages"),
        sa.CheckConstraint(
            _in("parse_status", PARSE_STATUSES), name="ck_past_papers_parse_status"
        ),
        sa.CheckConstraint(
            "NOT own_submission OR parse_status = 'not_parsed'",
            name="ck_past_papers_own_submission_not_parsed",
        ),
    )
    op.create_table(
        "past_questions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        *_created_updated(),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("module_id", sa.Uuid(), nullable=False),
        sa.Column("material_id", sa.Uuid(), nullable=False),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("number", sa.String(24), nullable=False),
        sa.Column("marks", sa.Numeric(5, 1), nullable=True),
        sa.Column("page", sa.SmallInteger(), nullable=False),
        sa.Column("anchor", sa.String(200), nullable=True),
        sa.Column("type", sa.String(20), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(10), nullable=False),
        sa.Column("status", sa.String(10), server_default="draft", nullable=False),
        sa.Column("no_good_topic", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.ForeignKeyConstraint(
            ["material_id", "user_id"],
            ["past_papers.material_id", "past_papers.user_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["material_id", "module_id"],
            ["materials.id", "materials.module_id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("id", "user_id", name="uq_past_questions_id_user"),
        sa.UniqueConstraint("id", "module_id", name="uq_past_questions_id_module"),
        sa.UniqueConstraint("id", "material_id", name="uq_past_questions_id_material"),
        sa.UniqueConstraint("material_id", "number", name="uq_past_questions_number"),
        sa.CheckConstraint("parent_id <> id", name="ck_past_questions_not_own_parent"),
        sa.CheckConstraint("marks >= 0", name="ck_past_questions_marks"),
        sa.CheckConstraint("page >= 1", name="ck_past_questions_page"),
        sa.CheckConstraint(
            _in("type", ("recall", "explain", "apply", "calculate", "essay")),
            name="ck_past_questions_type",
        ),
        sa.CheckConstraint(_in("source", ("ai", "student")), name="ck_past_questions_source"),
        sa.CheckConstraint(_in("status", ("draft", "confirmed")), name="ck_past_questions_status"),
    )
    # The self-FK needs the table's (id, material_id) unique first.
    op.create_foreign_key(
        "past_questions_parent_id_material_id_fkey",
        "past_questions",
        "past_questions",
        ["parent_id", "material_id"],
        ["id", "material_id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_past_questions_material_position", "past_questions", ["material_id", "position"]
    )
    op.create_table(
        "past_question_topics",
        sa.Column("question_id", sa.Uuid(), primary_key=True),
        sa.Column("topic_id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("module_id", sa.Uuid(), nullable=False),
        sa.Column("rank", sa.SmallInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["question_id", "module_id"],
            ["past_questions.id", "past_questions.module_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["question_id", "user_id"],
            ["past_questions.id", "past_questions.user_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["topic_id", "module_id"], ["topics.id", "topics.module_id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint("question_id", "rank", name="uq_past_question_topics_rank"),
        sa.CheckConstraint("rank BETWEEN 1 AND 3", name="ck_past_question_topics_rank"),
    )
    op.create_index("ix_past_question_topics_topic", "past_question_topics", ["topic_id"])
    op.execute(
        "INSERT INTO past_papers (material_id, user_id, module_id) "
        "SELECT id, user_id, module_id FROM materials WHERE kind = 'past_paper'"
    )


def downgrade() -> None:
    op.drop_table("past_question_topics")
    op.drop_table("past_questions")
    op.drop_table("past_papers")
