"""Past papers and their questions (Phase 6, ADR 0033).

- ``past_papers``: 1:1 with a material of kind ``past_paper`` (its own table, so
  ``materials`` stays generic). Keyed by ``material_id``; it has its own created_at and
  updated_at but no separate ``id`` (``TimestampedBase`` would add one, so it uses ``Base``).
- ``past_questions``: the marked parts of a paper (task 3 fills them), with a parent always on
  the same paper (composite self-FK through ``material_id``).
- ``past_question_topics``: up to three topics per question, ranked, from the same module.
- ``page_transcriptions``: the AI's reading of a scanned page of a past paper (ADR 0034),
  stored after redaction and ``scrub_text``.

Isolation follows ``app/models/academics.py``: composite FKs that carry ``user_id`` or
``module_id``, so no row can point at another user's row.

``excluded_pages`` is an array, not rows referencing ``material_pages``: re-extraction replaces
a material's pages, and an FK cascade would silently drop the exclusions and make those pages
sendable again. ``page_transcriptions`` has no FK to ``material_pages`` for the same reason:
a re-extraction would cascade away transcriptions that cost AI calls.
"""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.models.academics import _in
from app.models.base import Base, TimestampedBase

SITTINGS = ("test_1", "test_2", "test_3", "exam", "supplementary", "other")
PARSE_STATUSES = ("not_parsed", "parsing", "needs_review", "confirmed", "failed")
QUESTION_TYPES = ("recall", "explain", "apply", "calculate", "essay")
QUESTION_SOURCES = ("ai", "student")
QUESTION_STATUSES = ("draft", "confirmed")


class PastPaper(Base):
    __tablename__ = "past_papers"
    __table_args__ = (
        ForeignKeyConstraint(
            ["material_id", "user_id"], ["materials.id", "materials.user_id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["material_id", "module_id"],
            ["materials.id", "materials.module_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("material_id", "user_id", name="uq_past_papers_material_user"),
        CheckConstraint("year BETWEEN 1990 AND 2100", name="ck_past_papers_year"),
        CheckConstraint(_in("sitting", SITTINGS), name="ck_past_papers_sitting"),
        CheckConstraint("printed_total > 0", name="ck_past_papers_printed_total"),
        CheckConstraint("1 <= ALL(excluded_pages)", name="ck_past_papers_excluded_pages"),
        CheckConstraint(_in("parse_status", PARSE_STATUSES), name="ck_past_papers_parse_status"),
        # An own script is never parsed.
        CheckConstraint(
            "NOT own_submission OR parse_status = 'not_parsed'",
            name="ck_past_papers_own_submission_not_parsed",
        ),
    )
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 (as in TimestampedBase)

    material_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID]
    module_id: Mapped[uuid.UUID]
    year: Mapped[int | None] = mapped_column(SmallInteger)
    sitting: Mapped[str | None] = mapped_column(String(20))
    printed_total: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    # Page numbers (1-based), sorted and without repeats. Never sent to AI or parsed.
    excluded_pages: Mapped[list[int]] = mapped_column(
        ARRAY(SmallInteger), default=list, server_default=text("'{}'")
    )
    # "This is my own answered script": AI stays off for it (services/past_papers.py).
    own_submission: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    parse_status: Mapped[str] = mapped_column(
        String(20), default="not_parsed", server_default="not_parsed"
    )
    # Why the last parse failed, in words safe to show (ADR 0037).
    parse_error: Mapped[str | None] = mapped_column(Text)
    # The route keys that segmented and classified it: "seg; cls".
    parse_model: Mapped[str | None] = mapped_column(String(120))
    # The total the model read off the paper: shown beside printed_total, never copied into it.
    ai_total: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    @property
    def excluded_page_count(self) -> int:
        return len(self.excluded_pages)


class PastQuestion(TimestampedBase):
    """One marked part of a paper. Its ``anchor`` (first words) stays in the database: never
    logged, and never in eval results or PR text."""

    __tablename__ = "past_questions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["material_id", "user_id"],
            ["past_papers.material_id", "past_papers.user_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["material_id", "module_id"],
            ["materials.id", "materials.module_id"],
            ondelete="CASCADE",
        ),
        # A parent is always on the same paper.
        ForeignKeyConstraint(
            ["parent_id", "material_id"],
            ["past_questions.id", "past_questions.material_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "user_id", name="uq_past_questions_id_user"),
        UniqueConstraint("id", "module_id", name="uq_past_questions_id_module"),
        UniqueConstraint("id", "material_id", name="uq_past_questions_id_material"),
        UniqueConstraint("material_id", "number", name="uq_past_questions_number"),
        CheckConstraint("parent_id <> id", name="ck_past_questions_not_own_parent"),
        CheckConstraint("marks >= 0", name="ck_past_questions_marks"),
        CheckConstraint("page >= 1", name="ck_past_questions_page"),
        CheckConstraint(_in("type", QUESTION_TYPES), name="ck_past_questions_type"),
        CheckConstraint(_in("source", QUESTION_SOURCES), name="ck_past_questions_source"),
        CheckConstraint(_in("status", QUESTION_STATUSES), name="ck_past_questions_status"),
        Index("ix_past_questions_material_position", "material_id", "position"),
    )

    user_id: Mapped[uuid.UUID]
    module_id: Mapped[uuid.UUID]
    material_id: Mapped[uuid.UUID]
    parent_id: Mapped[uuid.UUID | None]
    # The full path, as metrics.qualify gives it: "2.a", "3.2.b".
    number: Mapped[str] = mapped_column(String(24))
    # Null on a parent whose marks are its parts'.
    marks: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    page: Mapped[int] = mapped_column(SmallInteger)
    # The first words (at most 12), to find it on the page.
    anchor: Mapped[str | None] = mapped_column(String(200))
    type: Mapped[str | None] = mapped_column(String(20))
    position: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(10), default="draft", server_default="draft")
    # Older-syllabus questions: no topic fits, and they stay out of the profile (ADR 0032).
    no_good_topic: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class PastQuestionTopic(Base):
    """A question's topics, best first (rank 1 to 3), all in the question's module."""

    __tablename__ = "past_question_topics"
    __table_args__ = (
        ForeignKeyConstraint(
            ["question_id", "module_id"],
            ["past_questions.id", "past_questions.module_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["question_id", "user_id"],
            ["past_questions.id", "past_questions.user_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["topic_id", "module_id"], ["topics.id", "topics.module_id"], ondelete="CASCADE"
        ),
        UniqueConstraint("question_id", "rank", name="uq_past_question_topics_rank"),
        CheckConstraint("rank BETWEEN 1 AND 3", name="ck_past_question_topics_rank"),
        Index("ix_past_question_topics_topic", "topic_id"),
    )

    question_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    topic_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID]
    module_id: Mapped[uuid.UUID]
    rank: Mapped[int] = mapped_column(SmallInteger)


class PageTranscription(Base):
    """A scanned page's text as the vision model read it (ADR 0034), after ``redact_text`` and
    ``scrub_text``. Keyed by (material, page): one per page, kept when pages are re-extracted."""

    __tablename__ = "page_transcriptions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["material_id", "user_id"], ["materials.id", "materials.user_id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["material_id", "module_id"],
            ["materials.id", "materials.module_id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("page_number >= 1", name="ck_page_transcriptions_page_number"),
    )
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 (as in TimestampedBase)

    material_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    page_number: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[uuid.UUID]
    module_id: Mapped[uuid.UUID]
    text: Mapped[str] = mapped_column(Text)
    # "provider/model" that read it, and the transcription prompt's version.
    model: Mapped[str | None] = mapped_column(String(120))
    prompt_version: Mapped[int | None] = mapped_column(SmallInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
