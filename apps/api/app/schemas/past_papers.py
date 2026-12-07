"""Schemas for a past paper's details (ADR 0033). Its questions have no API yet."""

from decimal import Decimal
from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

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
