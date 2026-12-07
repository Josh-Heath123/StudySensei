"""The parsing pipeline's pure parts (ADR 0037): numbers, building questions from a segmentation,
the checks computed on read, and the topic codes sent to the classifier.

Every text here is invented.
"""

import uuid

from hypothesis import given
from hypothesis import strategies as st

from app.schemas.past_papers import Segmentation, SegmentedPart
from app.services.past_papers.parsing import (
    QuestionFacts,
    TopicRow,
    build_questions,
    checks,
    known_codes,
    normalise,
    qualify,
    topic_codes,
)

LONG = "An invented paragraph about firewalls and packet filters. " * 5  # over 200 chars


def part(
    number: str,
    marks: float = 2,
    page: int = 1,
    parent: str | None = None,
    words: str = "Explain the idea",
) -> SegmentedPart:
    return SegmentedPart(number=number, parent=parent, marks=marks, page=page, first_words=words)


def seg(*parts: SegmentedPart) -> Segmentation:
    return Segmentation(total_marks=None, questions=list(parts))


# --- numbers ---


def test_numbers_are_normalised_and_qualified() -> None:
    assert normalise("Q1.1 (a)") == "1.1.a"
    assert normalise("1a.ii") == "1.a.ii"
    assert qualify("(b)", "3") == "3.b"
    assert qualify("3.2", "3") == "3.2"


# --- build_questions ---


def test_a_missing_parent_is_inferred_without_marks_on_its_first_childs_page() -> None:
    built = build_questions(seg(part("a", 3, 2, "2"), part("b", 4, 3, "2")))
    rows = [(q.number, q.parent, q.marks, q.page, q.position, q.inferred) for q in built.questions]
    assert rows == [
        ("2", None, None, 2, 0, True),
        ("2.a", "2", 3, 2, 1, False),
        ("2.b", "2", 4, 3, 2, False),
    ]


def test_every_level_of_a_deep_number_gets_its_parent() -> None:
    built = build_questions(seg(part("3.2.b", 5, 4)))
    assert [(q.number, q.parent) for q in built.questions] == [
        ("3", None),
        ("3.2", "3"),
        ("3.2.b", "3.2"),
    ]


def test_a_repeated_number_keeps_its_first_occurrence_and_reports_the_rest() -> None:
    built = build_questions(seg(part("1", 5), part("2", 3), part("Q1", 7), part("1", 9)))
    assert [(q.number, q.marks) for q in built.questions] == [("1", 5), ("2", 3)]
    assert built.repeats == ["1", "1"]


def test_a_parent_listed_after_its_children_takes_their_place_and_keeps_its_marks() -> None:
    built = build_questions(seg(part("4.1", 2, 3), part("4", 10, 3)))
    assert [(q.number, q.marks, q.inferred) for q in built.questions] == [
        ("4", 10, False),
        ("4.1", 2, False),
    ]
    assert built.repeats == []


def test_anchors_are_redacted_scrubbed_and_at_most_12_words() -> None:
    words = "Prof A Smith asked u12345678 to " + " ".join(f"w{i}" for i in range(20))
    [q] = build_questions(seg(part("1", words=words))).questions
    assert q.anchor is not None
    assert q.anchor.startswith("[name] asked [id] to")
    assert len(q.anchor.split()) <= 12


def test_a_part_without_a_number_is_dropped_and_counted() -> None:
    built = build_questions(seg(part("()"), part("1")))
    assert [q.number for q in built.questions] == ["1"]
    assert (built.repeats, built.unnumbered) == ([], 1)


labels = st.sampled_from(["1", "2", "3", "4", "a", "b", "c", "i", "ii"])
numbers = st.lists(labels, min_size=1, max_size=3).map(".".join)
parts_strategy = st.lists(
    st.builds(
        part,
        numbers,
        st.sampled_from([0.5, 1, 2, 3, 5, 10]),
        st.integers(1, 6),
    ),
    max_size=25,
)


def consistent(parts: list[SegmentedPart]) -> list[SegmentedPart]:
    """As PARTS_RULES asks: no listed part is another listed part's ancestor (repeats allowed)."""
    full = [normalise(p.number) for p in parts]
    return [
        p
        for p, n in zip(parts, full, strict=True)
        if not any(other.startswith(n + ".") for other in full)
    ]


@given(parts_strategy)
def test_every_parent_exists_earlier_and_numbers_are_unique(parts: list[SegmentedPart]) -> None:
    built = build_questions(seg(*parts)).questions
    seen: set[str] = set()
    for question in built:
        assert question.number not in seen
        if question.parent is not None:
            assert question.parent in seen
        seen.add(question.number)
    assert [q.position for q in built] == list(range(len(built)))


@given(parts_strategy.map(consistent))
def test_leaf_marks_are_the_inputs_less_the_dropped_repeats(parts: list[SegmentedPart]) -> None:
    built = build_questions(seg(*parts))
    parents = {q.parent for q in built.questions}
    leaves = [q for q in built.questions if q.number not in parents]
    first: dict[str, float] = {}
    for p in parts:
        first.setdefault(normalise(p.number), p.marks)
    assert {q.number: q.marks for q in leaves} == first
    dropped = sum(p.marks for p in parts) - sum(first.values())
    assert sum(q.marks or 0 for q in leaves) == sum(p.marks for p in parts) - dropped


# --- checks ---


def facts(
    number: str,
    marks: float | None = 2,
    page: int = 1,
    *,
    parent: str | None = None,
    anchor: str | None = None,
    topics: int = 1,
    no_good_topic: bool = False,
) -> QuestionFacts:
    return QuestionFacts(number, parent, marks, page, anchor, topics, no_good_topic)


def kinds(found: list) -> dict[str, list]:  # type: ignore[type-arg]
    return {c.kind: c for c in found}  # type: ignore[misc]


def test_marks_total_compares_leaf_marks_with_the_printed_total_first() -> None:
    questions = [facts("1", None), facts("1.a", 3, parent="1"), facts("1.b", 4, parent="1")]
    [check] = checks(questions, printed_total=10, ai_total=7, pages={})
    assert check.kind == "marks_total"
    assert (check.leaf_total, check.expected, check.source) == (7, 10, "printed")
    assert checks(questions, printed_total=7, ai_total=10, pages={}) == []


def test_marks_total_falls_back_to_the_total_read_off_the_paper() -> None:
    [check] = checks([facts("1", 5)], printed_total=None, ai_total=6, pages={})
    assert (check.expected, check.source) == (6, "ai")
    assert checks([facts("1", 5)], printed_total=None, ai_total=None, pages={}) == []


def test_duplicate_numbers_are_reported_with_their_numbers() -> None:
    [check] = checks([facts("1", 2)], printed_total=None, ai_total=None, pages={}, repeats=["1"])
    assert (check.kind, check.numbers) == ("duplicate_number", ["1"])


def test_gaps_among_siblings_are_found() -> None:
    questions = [
        facts("1"), facts("2", None), facts("2.a", parent="2"), facts("2.b", parent="2"),
        facts("2.d", parent="2"), facts("4"), facts("5", None), facts("5.i", parent="5"),
        facts("5.ii", parent="5"), facts("5.iv", parent="5"),
    ]  # fmt: skip
    [check] = checks(questions, printed_total=None, ai_total=None, pages={})
    assert check.kind == "number_gap"
    assert check.numbers == ["2.c", "3", "5.iii"]


def test_no_gap_when_siblings_are_in_sequence() -> None:
    questions = [facts("1"), facts("2"), facts("3", None), facts("3.a", parent="3")]
    assert checks(questions, printed_total=None, ai_total=None, pages={}) == []


def test_an_anchor_not_on_its_page_is_reported() -> None:
    pages = {1: "Question 1. Explain how a firewall filters packets. (5)", 2: LONG}
    questions = [
        facts("1", page=1, anchor="Explain how a firewall filters"),
        facts("2", page=2, anchor="Describe the waterfall model in detail"),
    ]
    [check] = checks(questions, printed_total=None, ai_total=None, pages=pages)
    assert (check.kind, check.numbers) == ("anchor_not_found", ["2"])


def test_a_page_with_text_and_no_part_starting_on_it_is_a_warning() -> None:
    pages = {1: LONG, 2: LONG, 3: "Short cover page", 4: LONG}
    questions = [facts("1", page=1), facts("2", page=4)]
    [check] = checks(questions, printed_total=None, ai_total=None, pages=pages)
    assert (check.kind, check.pages, check.level) == ("page_without_parts", [2], "warning")


def test_a_leaf_without_a_topic_is_reported_unless_marked_no_good_topic() -> None:
    questions = [
        facts("1", None, topics=0),  # a parent: not reported
        facts("1.a", parent="1", topics=0),
        facts("1.b", parent="1", topics=0, no_good_topic=True),
        facts("1.c", parent="1", topics=2),
    ]
    [check] = checks(questions, printed_total=None, ai_total=None, pages={})
    assert (check.kind, check.numbers) == ("no_topic", ["1.a"])


# --- topic codes ---


def row(name: str, position: int, parent: TopicRow | None = None) -> TopicRow:
    return TopicRow(uuid.uuid4(), name, parent.id if parent else None, position)


def test_topics_are_coded_in_tree_order_chapters_then_their_subtopics() -> None:
    security = row("Security", 1)
    process = row("Process", 0)
    rows = [
        row("Firewalls", 1, security),
        security,
        row("Waterfall", 0, process),
        process,
        row("Ciphers", 0, security),
    ]
    options, by_code = topic_codes(rows)
    assert [(o.code, o.name, o.chapter) for o in options] == [
        ("t1", "Process", "Process"),
        ("t2", "Waterfall", "Process"),
        ("t3", "Security", "Security"),
        ("t4", "Ciphers", "Security"),
        ("t5", "Firewalls", "Security"),
    ]
    assert by_code["t3"] == security.id
    # Stable whatever order the rows come in; codes unique.
    again, _ = topic_codes(list(reversed(rows)))
    assert again == options
    assert len({o.code for o in options}) == len(options)


def test_known_codes_keep_order_drop_unknown_and_repeats_and_stop_at_three() -> None:
    a, b, c, d = (uuid.uuid4() for _ in range(4))
    by_code = {"t1": a, "t2": b, "t3": c, "t4": d}
    assert known_codes(["t2", "t9", "T1", "t2", "t3", "t4"], by_code) == ([b, a, c], 1)
    assert known_codes([], by_code) == ([], 0)
