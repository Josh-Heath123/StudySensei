"""A paper's text, and each part's own text cut from it at the segmenter's ``first_words``.

Pure functions (unit-tested). The cut is what classification C2 embeds and sends: a part's
text runs from its anchor to the next part's anchor (at most ``MAX_PART_CHARS``), after its
question's stem (the text just before the question's first part, at most ``STEM_CHARS``).
"""

from collections.abc import Sequence
from dataclasses import dataclass

from app.ai.sources import NEARLY_EMPTY_CHARS
from app.services.past_papers.parsing import find_anchor, words_of
from app.services.past_papers.transcription import needs_transcription

MAX_PART_CHARS = 1200
STEM_CHARS = 400

# Moved into the app (ADR 0034); re-exported for the spike's runs.
__all__ = [
    "NEARLY_EMPTY_CHARS",
    "Anchor",
    "Cut",
    "cut_parts",
    "find_anchor",
    "needs_transcription",
    "words_of",
]


@dataclass(frozen=True)
class Anchor:
    number: str
    parent: str | None
    first_words: str


@dataclass(frozen=True)
class Cut:
    number: str
    text: str
    found: bool  # whether the anchor was found in the text


def cut_parts(text: str, anchors: Sequence[Anchor]) -> list[Cut]:
    words = words_of(text)
    positions: list[int | None] = []
    cursor = 0
    for anchor in anchors:
        at = find_anchor(words, anchor.first_words, cursor)
        positions.append(at)
        if at is not None:
            cursor = at + 1
    offsets = [words[p][1] if p is not None else None for p in positions]
    cuts: list[Cut] = []
    first_of_parent: dict[str | None, int] = {}
    for i, anchor in enumerate(anchors):
        start = offsets[i]
        if start is None:
            cuts.append(Cut(anchor.number, anchor.first_words, False))
            continue
        later = [o for o in offsets[i + 1 :] if o is not None and o > start]
        end = min(later[0] if later else len(text), start + MAX_PART_CHARS)
        own = text[start:end]
        key = anchor.parent if anchor.parent is not None else anchor.number
        stem_at = first_of_parent.setdefault(key, start)
        stem = text[max(0, stem_at - STEM_CHARS) : stem_at] if anchor.parent is not None else ""
        cuts.append(Cut(anchor.number, f"{stem}\n{own}".strip(), True))
    return cuts
