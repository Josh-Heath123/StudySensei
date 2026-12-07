"""S2's prompts. Segmentation A and B, classification C1 and their rules now live in the app
(``app.services.past_papers.prompts``, ADR 0037); C2 and the first versions stay here.

Course text only: a page's text, a page image, the module's topic names. Never anything
about the student (decision 0002); names printed on a paper are redacted first
(``privacy.redact_text``, and masks over page images).
"""

from collections.abc import Sequence

from app.ai.messages import Image, Message, system, user
from app.services.past_papers.parsing import TopicOption

# Moved into the app (ADR 0037): re-exported for the spike's runs. The app's versions carry
# UNTRUSTED and keep the paper inside <material> tags.
from app.services.past_papers.prompts import (
    CLASSIFY_RULES,
    PARTS_RULES,
    TYPES_GUIDE,
    PageText,
    page_segmentation_messages,
    paper_classification_messages,
    paper_text,
    segmentation_messages,
    topic_list,
)
from app.services.past_papers.transcription import TRANSCRIPTION_SYSTEM

__all__ = [
    "CLASSIFY_RULES",
    "PARTS_RULES",
    "PARTS_RULES_V1",
    "TRANSCRIPTION_SYSTEM",
    "TRANSCRIPTION_SYSTEM_V1",
    "TYPES_GUIDE",
    "PageText",
    "TopicOption",
    "page_segmentation_messages",
    "paper_classification_messages",
    "paper_text",
    "part_classification_messages",
    "segmentation_messages",
    "topic_list",
    "transcription_messages",
]

# The first version (S2 run 1), kept for the record: it gave no rule for nested numbers, and
# models answered with bare labels ("a" under question 2) and lost restarted item numbers.
PARTS_RULES_V1 = """How to list the parts:
- List every part that carries its own marks, in paper order, numbered as printed: "1a", "1a.ii",
  "3.2", "1.1(a)". A question with no sub-parts is one part ("4").
- Items that share one mark total (e.g. "a) Term one b) Term two ... [10]") are ONE part with
  that total.
- A bracketed total after the last sub-part (e.g. "[20]") is the question's total, not a part.
- parent: the enclosing question's number ("3" for "3.2"), or null for a whole question.
- marks: the part's own marks as printed, e.g. "(5)", "[5]", "(5 marks)".
- page: the page where the part starts.
- first_words: the first words of the part's own text (not its number), at most 12.
- The paper may include a memo or model answers. Skip them: list questions only.
- Never invent a part that isn't printed. Never merge two printed parts that each carry marks."""


# Version 2 moved into the app (ADR 0034): ``TRANSCRIPTION_SYSTEM`` is imported above.
# Run 1's prompt, kept for the record: it lost the right-margin marks of one scanned page.
TRANSCRIPTION_SYSTEM_V1 = (
    "You transcribe one page of a university test paper into plain text for software "
    "that splits papers into questions. Copy the printed text faithfully, top to bottom. "
    "Keep every question number and label exactly as printed (Question 3, 3.2, a), (ii)) "
    "and every mark as printed ((5), [10], (2 marks)), on the line where it appears. "
    "Keep tables as rows of text. For a figure or diagram write [figure: a few words]. "
    "Leave out handwriting, stamps and blank answer lines. Reply with the text only."
)


def transcription_messages(page_number: int, image: Image) -> list[Message]:
    return [system(TRANSCRIPTION_SYSTEM), user(f"Page {page_number}.", image)]


def part_classification_messages(
    number: str, marks: float, text: str, options: Sequence[TopicOption]
) -> list[Message]:
    """Classification C2: one part, with its candidate topics (the closest by meaning)."""
    return [
        system(
            "You classify one part of a university test paper by topic and by question type. "
            'Reply in JSON: {"topics": [codes], "type": string}.\n\n' + CLASSIFY_RULES
        ),
        user(
            f"Candidate topics:\n{topic_list(options)}\n\n"
            f"Part {number} ({marks:g} marks):\n{text.strip()}"
        ),
    ]
