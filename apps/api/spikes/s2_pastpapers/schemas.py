"""The schemas S2's prompts answer in. Every reply is validated against one of these (and
repaired once by the client) before it is used; nothing here is stored by the app.

A, B and C1's schemas now live in the app (``app.schemas.past_papers``, ADR 0037).
"""

from pydantic import BaseModel, ConfigDict, Field

# Moved into the app (ADR 0037); re-exported for the spike's runs.
from app.schemas.past_papers import (
    MAX_FIRST_WORDS,
    ClassifiedPart,
    PageSegmentation,
    PaperClassification,
    QuestionType,
    Segmentation,
    SegmentedPart,
)

__all__ = [
    "MAX_FIRST_WORDS",
    "ClassifiedPart",
    "PageSegmentation",
    "PaperClassification",
    "PartClassification",
    "QuestionType",
    "Segmentation",
    "SegmentedPart",
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PartClassification(_Strict):
    """Classification C2: one part, choosing from its candidate topics."""

    topics: list[str] = Field(min_length=1, max_length=3, description="Topic codes, best first")
    type: QuestionType
