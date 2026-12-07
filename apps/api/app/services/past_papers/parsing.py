"""Finding a past paper's questions: the pure parts (ADR 0037; from spike S2, ADR 0032).

- **Numbers:** ``normalise`` ("Q1.1 (a)" → "1.1.a") and ``qualify`` (a bare label under its
  parent: "(b)" under "3" → "3.b"). Code, not the model, decides a part's full number.
- **build_questions:** a segmentation → the questions to store, in paper order. A parent that
  isn't listed is inferred (no marks, on its first child's page), so every question but a root
  has its parent before it. A repeated number keeps its first occurrence; the rest are
  reported, for the ``duplicate_number`` check. Anchors are the first words after
  ``redact_text`` and ``scrub_text``.
- **checks:** worked out each time the questions are read, never stored.
- **topic_codes:** the module's topics in tree order, coded t1…tn for the classifier.
- **find_anchor:** where a part's first words begin in its page's text.
"""

import re
import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from app.ai.redaction import redact_text
from app.ai.sources import NEARLY_EMPTY_CHARS, scrub_text
from app.schemas.past_papers import CheckKind, Segmentation

MAX_ANCHOR_WORDS = 12

# --- numbers ----------------------------------------------------------------------------

_TOKENS = re.compile(r"[0-9]+|[a-z]+")
_PREFIXES = ("question", "q", "vraag")


def normalise(number: str) -> str:
    """Lower case, the runs of digits and letters joined with dots, a leading "q"/"question"
    dropped: "1.1(a)", "1.1a" and "Q1.1 (a)" are all "1.1.a"."""
    tokens = _TOKENS.findall(number.lower())
    while tokens and tokens[0] in _PREFIXES:
        tokens = tokens[1:]
    return ".".join(tokens)


def qualify(number: str, parent: str | None) -> str:
    """The full number: a bare label ("a", "(b)", "2") under a parent ("3") becomes "3.a",
    "3.b", "3.2"; a number that already starts with its parent is kept."""
    if not parent:
        return number
    own, head = normalise(number), normalise(parent)
    if not head or own == head or own.startswith(head + "."):
        return number
    return f"{head}.{own}"


def parent_of(number: str) -> str | None:
    """The enclosing number of a normalised one: "3.2.b" → "3.2"; a root has none."""
    head, dot, _ = number.rpartition(".")
    return head if dot else None


# --- build_questions --------------------------------------------------------------------


@dataclass
class NewQuestion:
    number: str  # normalised, e.g. "2.a"
    parent: str | None  # its parent's number
    marks: float | None  # None on an inferred parent
    page: int
    anchor: str | None
    position: int
    inferred: bool  # created as a parent nobody listed


@dataclass
class Built:
    questions: list[NewQuestion]
    # Numbers listed again after their first occurrence (dropped), in reply order.
    repeats: list[str] = field(default_factory=list)
    # Parts whose number had no digit or letter in it (dropped).
    unnumbered: int = 0


def anchor_of(first_words: str) -> str | None:
    words = scrub_text(redact_text(first_words)).split()[:MAX_ANCHOR_WORDS]
    return " ".join(words) or None


def build_questions(segmentation: Segmentation) -> Built:
    by_number: dict[str, NewQuestion] = {}
    order: list[NewQuestion] = []
    built = Built(order)

    def ensure(number: str, page: int) -> None:
        """Create ``number`` (and its ancestors) as an inferred parent if it isn't there."""
        if number in by_number:
            return
        parent = parent_of(number)
        if parent is not None:
            ensure(parent, page)
        question = NewQuestion(number, parent, None, page, None, len(order), True)
        by_number[number] = question
        order.append(question)

    for part in segmentation.questions:
        number = normalise(qualify(part.number, part.parent))
        if not number:
            built.unnumbered += 1
            continue
        existing = by_number.get(number)
        if existing is not None:
            if existing.inferred:
                # A parent listed after its children: it takes the inferred one's place.
                existing.marks, existing.anchor = part.marks, anchor_of(part.first_words)
                existing.page, existing.inferred = min(existing.page, part.page), False
            else:
                built.repeats.append(number)
            continue
        parent = parent_of(number)
        if parent is not None:
            ensure(parent, part.page)
        question = NewQuestion(
            number, parent, part.marks, part.page, anchor_of(part.first_words), len(order), False
        )
        by_number[number] = question
        order.append(question)
    return built


# --- topic codes ------------------------------------------------------------------------


@dataclass(frozen=True)
class TopicRow:
    id: uuid.UUID
    name: str
    parent_id: uuid.UUID | None
    position: int


@dataclass(frozen=True)
class TopicOption:
    code: str  # "t12"
    name: str
    chapter: str  # the chapter's name; equal to ``name`` for a chapter


def topic_codes(topics: Iterable[TopicRow]) -> tuple[list[TopicOption], dict[str, uuid.UUID]]:
    """The topics in tree order (each chapter, then its subtopics), coded t1…tn; and each
    code's topic. Stable whatever order the rows come in."""
    rows = sorted(topics, key=lambda t: (t.position, t.name, str(t.id)))
    by_id = {t.id: t for t in rows}

    def chapter(t: TopicRow) -> TopicRow:
        while t.parent_id is not None and t.parent_id in by_id:
            t = by_id[t.parent_id]
        return t

    ordered: list[TopicRow] = []
    for root in (t for t in rows if t.parent_id is None):
        ordered.append(root)
        ordered += [t for t in rows if t.parent_id is not None and chapter(t).id == root.id]
    options = [
        TopicOption(f"t{n}", t.name, chapter(t).name) for n, t in enumerate(ordered, start=1)
    ]
    return options, {o.code: t.id for o, t in zip(options, ordered, strict=True)}


def known_codes(
    codes: Sequence[str], by_code: Mapping[str, uuid.UUID]
) -> tuple[list[uuid.UUID], int]:
    """Up to 3 known codes' topics, in order and without repeats; and how many codes were
    unknown (dropped)."""
    topics: list[uuid.UUID] = []
    unknown = 0
    for code in codes:
        topic = by_code.get(code.strip().lower())
        if topic is None:
            unknown += 1
        elif topic not in topics and len(topics) < 3:
            topics.append(topic)
    return topics, unknown


# --- anchors in page text ---------------------------------------------------------------

_WORD = re.compile(r"[a-z0-9]+")


def words_of(text: str) -> list[tuple[str, int]]:
    """Lower-case words with their start offsets."""
    return [(m.group(), m.start()) for m in _WORD.finditer(text.lower())]


def find_anchor(words: Sequence[tuple[str, int]], first_words: str, start: int) -> int | None:
    """The word index where ``first_words`` (up to its first 6 words) begins, at or after
    word ``start``; a shorter prefix (down to 3 words) is tried when the whole isn't found."""
    wanted = _WORD.findall(first_words.lower())[:6]
    tokens = [w for w, _ in words]
    for size in range(len(wanted), min(3, len(wanted)) - 1, -1):
        probe = wanted[:size]
        if not probe:
            break
        for i in range(start, len(tokens) - size + 1):
            if tokens[i : i + size] == probe:
                return i
    return None


# --- checks -----------------------------------------------------------------------------


@dataclass(frozen=True)
class QuestionFacts:
    """What the checks need of a stored question."""

    number: str
    parent: str | None
    marks: float | None
    page: int
    anchor: str | None
    topics: int
    no_good_topic: bool


@dataclass(frozen=True)
class Check:
    kind: CheckKind
    numbers: list[str] = field(default_factory=list)
    pages: list[int] = field(default_factory=list)
    level: Literal["problem", "warning"] = "problem"
    leaf_total: float | None = None
    expected: float | None = None
    source: Literal["printed", "ai"] | None = None


def number_key(number: str) -> tuple[tuple[int, int, str], ...]:
    """Sorts numbers as a paper does: "2.c" before "3", "9" before "10"."""
    return tuple(
        (0, int(token), "") if token.isdigit() else (1, _ROMAN.get(token, 0), token)
        for token in number.split(".")
    )


def leaf_marks(questions: Sequence[QuestionFacts]) -> float:
    parents = {q.parent for q in questions}
    return sum(q.marks or 0 for q in questions if q.number not in parents)


_ROMAN = {
    "i": 1,
    "ii": 2,
    "iii": 3,
    "iv": 4,
    "v": 5,
    "vi": 6,
    "vii": 7,
    "viii": 8,
    "ix": 9,
    "x": 10,
}
_ROMAN_BACK = {v: k for k, v in _ROMAN.items()}


def _gaps(labels: Sequence[str]) -> list[str]:
    """Labels missing between siblings' first and last: 1, 2, 4 → 3; a, b, d → c;
    i, ii, iv → iii. Mixed or unreadable labels give none."""
    if not labels:
        return []
    if all(label.isdigit() for label in labels):
        values = sorted({int(label) for label in labels})
        return [str(v) for v in range(values[0], values[-1] + 1) if v not in values]
    if all(label in _ROMAN for label in labels) and any(len(label) > 1 for label in labels):
        values = sorted({_ROMAN[label] for label in labels})
        missing = range(values[0], values[-1] + 1)
        return [_ROMAN_BACK[v] for v in missing if v not in values]
    if all(len(label) == 1 and label.isalpha() for label in labels):
        values = sorted({ord(label) for label in labels})
        return [chr(v) for v in range(values[0], values[-1] + 1) if v not in values]
    return []


def checks(
    questions: Sequence[QuestionFacts],
    *,
    printed_total: float | None,
    ai_total: float | None,
    pages: Mapping[int, str],
    repeats: Sequence[str] = (),
) -> list[Check]:
    """What to look at before the questions count. ``pages``: the paper's page texts as sent
    (left-out pages aren't there); ``repeats``: numbers the parse dropped as repeats."""
    found: list[Check] = []

    expected, source = (printed_total, "printed") if printed_total is not None else (ai_total, "ai")
    total = leaf_marks(questions)
    if expected is not None and abs(total - expected) > 1e-6:
        found.append(
            Check(
                "marks_total",
                leaf_total=total,
                expected=expected,
                source="printed" if source == "printed" else "ai",
            )
        )

    counts: dict[str, int] = defaultdict(int)
    for q in questions:
        counts[q.number] += 1
    duplicates = sorted({n for n, c in counts.items() if c > 1}) + list(repeats)
    if duplicates:
        found.append(Check("duplicate_number", numbers=list(dict.fromkeys(duplicates))))

    siblings: dict[str | None, list[str]] = defaultdict(list)
    for q in questions:
        siblings[q.parent].append(q.number.rpartition(".")[2])
    missing = [
        f"{parent}.{label}" if parent else label
        for parent, labels in siblings.items()
        for label in _gaps(labels)
    ]
    if missing:
        found.append(Check("number_gap", numbers=sorted(missing, key=number_key)))

    lost = [
        q.number
        for q in questions
        if q.anchor
        and q.page in pages
        and find_anchor(words_of(pages[q.page]), q.anchor, 0) is None
    ]
    if lost:
        found.append(Check("anchor_not_found", numbers=lost))

    starts = {q.page for q in questions}
    empty = [
        page
        for page, text in sorted(pages.items())
        if len(text.strip()) >= NEARLY_EMPTY_CHARS and page not in starts
    ]
    if empty:
        found.append(Check("page_without_parts", pages=empty, level="warning"))

    parents = {q.parent for q in questions}
    untopiced = [
        q.number
        for q in questions
        if q.number not in parents and q.topics == 0 and not q.no_good_topic
    ]
    if untopiced:
        found.append(Check("no_topic", numbers=untopiced))
    return found
