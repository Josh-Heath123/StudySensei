"""Schemas for a past paper's details (ADR 0033), its transcription (ADR 0034), the AI's replies
when finding and classifying its questions, and the questions it found (ADR 0037)."""

import uuid
from decimal import Decimal
from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.academics import _Update

Sitting = Literal["test_1", "test_2", "test_3", "exam", "supplementary", "other"]
ParseStatus = Literal["not_parsed", "parsing", "needs_review", "confirmed", "failed"]
Year = Annotated[int, Field(ge=1990, le=2100)]
PrintedTotal = Annotated[Decimal, Field(gt=0, max_digits=5, decimal_places=1)]
PageNumber = Annotated[int, Field(ge=1, le=32767)]


class PaperDetails(BaseModel):
    """The past-paper fields an upload may carry (all optional)."""

    year: Year | None = None
    sitting: Sitting | None = None
    printed_total: PrintedTotal | None = None
    own_submission: bool | None = None

    def given(self) -> bool:
        return any(v is not None for v in self.model_dump().values())


class PastPaperUpdate(_Update):
    nullable: ClassVar[frozenset[str]] = frozenset({"year", "sitting", "printed_total"})

    year: Year | None = None
    sitting: Sitting | None = None
    printed_total: PrintedTotal | None = None
    # Pages never sent to AI or parsed: stored sorted, without repeats.
    excluded_pages: Annotated[list[PageNumber], Field(max_length=2000)] | None = None
    # "This is my own answered script": turns AI off for it, and it's never parsed.
    own_submission: bool | None = None


class PastPaperSummary(BaseModel):
    """What the materials list shows of a past paper."""

    model_config = ConfigDict(from_attributes=True)

    year: int | None
    sitting: Sitting | None
    own_submission: bool
    excluded_page_count: int


class PastPaperOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    year: int | None
    sitting: Sitting | None
    # The total printed on the paper, when it prints one.
    printed_total: float | None
    # Sorted page numbers, never sent to AI or parsed.
    excluded_pages: list[int]
    own_submission: bool
    parse_status: ParseStatus
    question_count: int


TranscriptionStatus = Literal["idle", "queued", "running", "failed"]
TranscriptionBlock = Literal["ai_off", "own_script", "details_missing", "nothing_to_do"]


class TranscriptionOut(BaseModel):
    """A past paper's scanned pages and their transcription by AI (ADR 0034)."""

    # Pages that may be sent now: scanned (or nearly empty), not left out, not yet done.
    pages_needed: list[int]
    # Pages with a transcription (left-out pages aside).
    pages_done: list[int]
    # Why no page may be sent, when none may; null otherwise.
    blocked: TranscriptionBlock | None
    status: TranscriptionStatus
    # Why the last run stopped, in words safe to show; null unless status is failed.
    error: str | None


# --- the AI's replies (moved from spike S2, ADR 0032) ---------------------------------------

QuestionType = Literal["recall", "explain", "apply", "calculate", "essay"]
MAX_FIRST_WORDS = 12


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SegmentedPart(_Strict):
    """One part of a paper that carries its own marks."""

    number: str = Field(min_length=1, max_length=24, description='As printed, e.g. "3.2" or "1a"')
    parent: str | None = Field(
        default=None, max_length=24, description="The enclosing question's number, or null"
    )
    marks: float = Field(ge=0, le=200)
    page: int = Field(ge=1, le=500, description="The page where the part starts")
    first_words: str = Field(
        max_length=200, description="The first words of the part's own text, at most 12"
    )

    @field_validator("first_words")
    @classmethod
    def _short(cls, value: str) -> str:
        # A few words over is trimmed rather than refused: they're only an anchor.
        return " ".join(value.split()[:MAX_FIRST_WORDS])


class Segmentation(_Strict):
    """Segmentation A: a whole paper in one call."""

    total_marks: float | None = Field(
        default=None, ge=0, le=500, description="The total printed on the paper, or null"
    )
    questions: list[SegmentedPart] = Field(max_length=150)


class PageSegmentation(_Strict):
    """Segmentation B: one page, carrying over from the page before."""

    total_marks: float | None = Field(
        default=None, ge=0, le=500, description="A paper total printed on this page, or null"
    )
    questions: list[SegmentedPart] = Field(max_length=60, description="Parts that start here")
    last_number: str | None = Field(
        default=None, max_length=24, description="The last part's number on this page"
    )
    open_parent: str | None = Field(
        default=None,
        max_length=24,
        description="The question still open at the bottom of the page, or null",
    )


class ClassifiedPart(_Strict):
    number: str = Field(min_length=1, max_length=24)
    topics: list[str] = Field(min_length=1, max_length=3, description="Topic codes, best first")
    type: QuestionType


class PaperClassification(_Strict):
    """Classification C1: every part of a paper in one call."""

    questions: list[ClassifiedPart] = Field(max_length=150)


# --- the questions found, for the API ---------------------------------------------------------

ParseJobStatus = Literal["idle", "queued", "running", "failed"]
CheckKind = Literal[
    "marks_total",
    "duplicate_number",
    "number_gap",
    "anchor_not_found",
    "page_without_parts",
    "no_topic",
]


class QuestionTopicOut(BaseModel):
    topic_id: uuid.UUID
    name: str
    rank: int


class QuestionOut(BaseModel):
    """One marked part (or a parent whose marks are its parts'). Its anchor stays in the
    database: it's never returned."""

    id: uuid.UUID
    number: str
    parent_id: uuid.UUID | None
    marks: float | None
    page: int
    type: QuestionType | None
    status: Literal["draft", "confirmed"]
    source: Literal["ai", "student"]
    no_good_topic: bool
    topics: list[QuestionTopicOut]


class CheckOut(BaseModel):
    """Something to look at before the questions count, worked out when they're read."""

    kind: CheckKind
    # "problem" or, for a page where no part starts (covers, memo pages), "warning".
    level: Literal["problem", "warning"]
    numbers: list[str]
    pages: list[int]
    # marks_total only: the leaf marks' sum, the total it's compared with, and where that's from.
    leaf_total: float | None = None
    expected: float | None = None
    source: Literal["printed", "ai"] | None = None


class QuestionsOut(BaseModel):
    """A past paper's questions as found by AI, with the checks on them (ADR 0037)."""

    parse_status: ParseStatus
    # Why the last parse failed, in words safe to show.
    parse_error: str | None
    # The models that segmented and classified it: "seg; cls".
    parse_model: str | None
    # The parse job: idle, queued, running, or failed (its words in parse_error).
    job: ParseJobStatus
    # Why it can't be parsed now, in plain words; null when it can.
    blocked: str | None
    printed_total: float | None
    # The total the model read off the paper; never copied into printed_total.
    ai_total: float | None
    # The sum of the leaf questions' marks.
    marks_sum: float
    questions: list[QuestionOut]
    checks: list[CheckOut]
