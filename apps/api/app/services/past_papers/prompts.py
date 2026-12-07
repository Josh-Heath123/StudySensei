"""Finding and classifying a past paper's questions: the prompts (ADR 0037; from spike S2).

Course text only: the paper's pages as ``paper_pages_for_prompt`` gives them (left-out pages
gone, names redacted, student numbers and emails scrubbed) and the module's topic names. Never
the paper's title or anything about the student (decision 0002). Every system prompt carries
``UNTRUSTED``, and the paper sits inside a ``<material>`` tag.

- **A** (``segmentation_messages``): the whole paper in one call, on the ``long`` role.
- **B** (``page_segmentation_messages``): one page at a time, carrying the last number and the
  open question over, on the ``smart`` role; only when A fails.
- **C1** (``paper_classification_messages``): every part in one call, with every topic coded
  t1…tn, on the ``long`` role.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from app.ai.messages import Message, system, user
from app.ai.sources import UNTRUSTED
from app.services.past_papers.parsing import TopicOption

TYPES_GUIDE = """Question types (pick one):
- recall: state, define, name or list facts.
- explain: describe or explain how or why something works, in the student's own words.
- apply: use knowledge on a given scenario, example, figure, table or data.
- calculate: carry out a procedure to a worked result (a count, a cipher, a computed value).
- essay: an extended argued discussion, usually 5 marks or more, judged on reasoning."""

# Version 2 (S2 run 2): full numbers from the top, with an invented example of restarted items.
PARTS_RULES = """How to list the parts:
- List every part that carries its own marks, in paper order. Never list a question itself
  when its parts are listed.
- number: the part's FULL number from the top, never a bare label. Join the levels with dots:
  Question 2 with parts a), b) gives "2.a", "2.b"; part (ii) of 1 a) gives "1.a.ii". When a
  question numbers its items afresh (Question 3 with items 1., 2. and item 2 with (a), (b)),
  include the item: "3.1", "3.2.a", "3.2.b". A question with no sub-parts is "4".
- Items that share one mark total (e.g. "a) Term one b) Term two ... [10]") are ONE part with
  that total.
- A bracketed total after a question's last part (e.g. "[20]") is the question's total, not a part.
- parent: the enclosing number in the same form ("3.2" for "3.2.a", "3" for "3.1"), or null.
- marks: the part's own marks as printed, e.g. "(5)", "[5]", "(5 marks)".
- page: the page where the part starts.
- first_words: the first words of the part's own text (not its number), at most 12.
- The paper may include a memo or model answers. Skip them: list questions only.
- Never invent a part that isn't printed. Never merge two printed parts that each carry marks.
- Check: the parts' marks should add up to the paper total when one is printed."""

CLASSIFY_RULES = (
    "Choose 1 to 3 topic codes per part, the best first. Prefer the most specific topic "
    "(a subtopic) that the part is about; give a chapter code only when no subtopic fits. "
    "Use only codes from the list. If the paper uses older chapter names or numbers, ignore "
    "them and judge by content.\n\n" + TYPES_GUIDE
)


@dataclass(frozen=True)
class PageText:
    number: int
    text: str


def paper_text(pages: Sequence[PageText]) -> str:
    return "\n\n".join(f"=== Page {p.number} ===\n{p.text.strip()}" for p in pages)


def _material(pages: Sequence[PageText]) -> str:
    return f"<material>\n{paper_text(pages)}\n</material>"


SEGMENT_SYSTEM = (
    "You split a university test paper into its marked parts.\n\n" + UNTRUSTED + "\n\n"
    "Reply in JSON: "
    '{"total_marks": number or null, "questions": [{"number", "parent", "marks", '
    '"page", "first_words"}]}. total_marks is the paper total if one is printed, '
    "else null.\n\n" + PARTS_RULES
)

PAGE_SEGMENT_SYSTEM = (
    "You split one page of a university test paper into the marked parts that START on "
    "this page.\n\n" + UNTRUSTED + "\n\n"
    "Reply in JSON: "
    '{"total_marks": number or null, "questions": [{"number", "parent", "marks", '
    '"page", "first_words"}], "last_number": string or null, '
    '"open_parent": string or null}. total_marks: a paper total printed on this page, '
    "else null. last_number: the last part's number on this page (or the previous "
    "page's when none starts here). open_parent: the question still open at the "
    "bottom of the page, or null.\n\n" + PARTS_RULES
)

CLASSIFY_SYSTEM = (
    "You classify the parts of a university test paper by the module's topics and by "
    "question type.\n\n" + UNTRUSTED + "\n\n"
    'Reply in JSON: {"questions": [{"number", "topics", "type"}]}, one '
    "entry per part number given, in the same order.\n\n" + CLASSIFY_RULES
)


def segmentation_messages(pages: Sequence[PageText]) -> list[Message]:
    """Segmentation A: the whole paper at once."""
    return [system(SEGMENT_SYSTEM), user(_material(pages))]


def page_segmentation_messages(
    page: PageText, *, last_number: str | None, open_parent: str | None
) -> list[Message]:
    """Segmentation B: one page, with the previous page's last number and open question."""
    carry = (
        f"The previous page ended at part {last_number!r}"
        + (f", inside question {open_parent!r}" if open_parent else "")
        + ". Until this page shows a new question heading (such as 'Question 4'), every part "
        "on it belongs to that open question: a numbered item at the top of the page ('3.', "
        "'(c)') is the next item of the open question, never a new question, and its number "
        "includes the open question's number."
        if last_number
        else "This is the first page."
    )
    return [system(PAGE_SEGMENT_SYSTEM), user(f"{carry}\n\n{_material([page])}")]


def topic_list(options: Sequence[TopicOption]) -> str:
    lines: list[str] = []
    for option in options:
        if option.name == option.chapter:
            lines.append(f"{option.code}: {option.name}")
        else:
            lines.append(f"  {option.code}: {option.name} (in {option.chapter})")
    return "\n".join(lines)


def paper_classification_messages(
    pages: Sequence[PageText], numbers: Sequence[str], options: Sequence[TopicOption]
) -> list[Message]:
    """Classification C1: every part of a paper in one call, with the module's topics."""
    return [
        system(CLASSIFY_SYSTEM),
        user(
            f"Topics:\n{topic_list(options)}\n\nParts to classify: {', '.join(numbers)}\n\n"
            f"Paper:\n{_material(pages)}"
        ),
    ]
