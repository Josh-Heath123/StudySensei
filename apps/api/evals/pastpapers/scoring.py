"""Pure scoring for the past-paper parsing eval (unit-tested; numbers only).

Spike S2's metrics (``spikes.s2_pastpapers.metrics``) do the matching. This adds what the app's
eval reports beside S2's figures: agreement over ALL key parts (a part the classifier didn't
answer counts as a disagreement), and the strong-only figures over all strong parts.
"""

from collections.abc import Sequence
from typing import Any

from spikes.s2_pastpapers.metrics import ClassificationScore, KeyPart, pct

SEGMENTATION_TARGET = 90.0
CHAPTER_TARGET = 80.0


def classification_summary(score: ClassificationScore, key: Sequence[KeyPart]) -> dict[str, Any]:
    strong = sum(not part.weak for part in key)
    return {
        "parts": score.parts,
        "answered": score.answered,
        # Over all key parts: unanswered counts as disagreement.
        "chapter_agree": score.chapter_agree,
        "chapter_pct": pct(score.chapter_agree, score.parts),
        "subtopic_agree": score.subtopic_agree,
        "subtopic_pct": pct(score.subtopic_agree, score.parts),
        "type_agree": score.type_agree,
        "type_pct": pct(score.type_agree, score.parts),
        # S2's figure: over the parts answered.
        "chapter_pct_answered": pct(score.chapter_agree, score.answered),
        "subtopic_pct_answered": pct(score.subtopic_agree, score.answered),
        "type_pct_answered": pct(score.type_agree, score.answered),
        # Parts whose key topic fits well (not "weak").
        "strong_parts": strong,
        "strong_answered": score.strong_answered,
        "strong_chapter_pct": pct(score.strong_chapter_agree, strong),
        "strong_subtopic_pct": pct(score.strong_subtopic_agree, strong),
        "strong_chapter_pct_answered": pct(score.strong_chapter_agree, score.strong_answered),
    }


def add_scores(total: ClassificationScore, score: ClassificationScore) -> None:
    for name in vars(total):
        setattr(total, name, getattr(total, name) + getattr(score, name))
