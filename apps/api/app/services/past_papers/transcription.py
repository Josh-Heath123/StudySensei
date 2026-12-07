"""Transcribing a past paper's scanned pages with a vision model (ADR 0034).

- **Which pages:** a page needs it when it has no text layer (``is_scanned``) or under
  ``NEARLY_EMPTY_CHARS`` characters of one (a title over a scanned image). Which of those may
  go is decided in a query in ``app.ai.sources`` (``transcribable_pages``).
- **What's sent:** the page image alone (``render_page``, ``RENDER_WIDTH`` pixels wide) and
  ``TRANSCRIPTION_SYSTEM``; nothing about the student. Images aren't masked: printed staff
  names are course information, and a page with anyone's answers, marks or name is the
  student's to leave out, which ``transcribable_pages`` enforces.
- **What's kept:** the reply after ``redact_text`` and then ``scrub_text``.
- **Status and queueing** for the API: ``transcription_status``, ``queue_transcription``.
"""

import io
import re
import uuid
from typing import Literal

import pypdfium2 as pdfium
from PIL import Image as PILImage
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.messages import Image, Message, system, user
from app.ai.sources import (
    NEARLY_EMPTY_CHARS,
    BlockReason,
    transcribable_pages,
    transcription_block,
)
from app.jobs import queue
from app.jobs.kinds import TRANSCRIBE_PAGES
from app.models import Job, Material, PageTranscription, PastPaper
from app.schemas.past_papers import TranscriptionOut
from app.services.errors import Conflict, Invalid, NotFound

# --- which pages ------------------------------------------------------------------------


def needs_transcription(is_scanned: bool, char_count: int) -> bool:
    """A page with no text layer, or too little of one to be the page's content."""
    return is_scanned or char_count < NEARLY_EMPTY_CHARS


# --- redaction --------------------------------------------------------------------------

REDACTED = "[name]"
_TITLE = r"(?:Prof|Professor|Dr|Mr|Mrs|Ms|Miss)\.?"
_NAME = r"(?:\s+(?:[A-Z]\.\s*)*[A-Z][a-z'\-]+){1,3}"
_INITIALS = r"(?:\s+(?:[A-Z]\.?\s*){1,3})?"
STAFF_NAME = re.compile(rf"\b{_TITLE}{_INITIALS}{_NAME}")
# In capitals: "PROF J SMITH", "DR J. DOE", "PROF SMITH". Without an initial only after PROF,
# so "DR SITE" (disaster recovery) and "MS WORD" stay.
_CAPS_SURNAME = r"(?:[ \t]+[A-Z][A-Z'\-]+){1,3}\b"
_CAPS_INITIALS = r"(?:[ \t]+[A-Z]\.?(?=[ \t]))+"
STAFF_NAME_CAPS = re.compile(
    rf"\b(?:(?:PROF|PROFESSOR|DR|MRS|MR|MS|MISS)\.?{_CAPS_INITIALS}|PROF(?:ESSOR)?\.?)"
    rf"{_CAPS_SURNAME}"
)
_LABEL = (
    r"(?:(?:internal|external|first|second)[ \t]+)?"
    r"(?:examiner|moderator|lecturer|invigilator)s?"
)
# A label at the start of a line, then a colon, a tab or a wide gap (a table cell).
LABEL_LINE = re.compile(rf"(?im)^([ \t]*{_LABEL}(?:[ \t]*:|\t|[ \t]{{2,}})[ \t]*)(.*)$")
# A line holding only names: each an optional title and one to four capitalised words or
# initials, joined by commas, "and" or "&".
_ONE_NAME = r"(?:(?:Prof|Professor|Dr|Mr|Mrs|Ms|Miss)\.?\s+)?(?:[A-Z][A-Za-z'\-]*\.?\s*){1,4}"
NAME_ONLY = re.compile(rf"^{_ONE_NAME}(?:(?:,|\band\b|&)\s*{_ONE_NAME})*$")


def _is_name_only(line: str) -> bool:
    stripped = line.strip()
    return (
        bool(stripped)
        and NAME_ONLY.match(stripped) is not None
        and not any(ch.isdigit() for ch in stripped)
    )


def redact_text(text: str) -> str:
    """Staff names out of a page's text, before it's stored or sent.

    - A line labelled Examiner(s), Internal/External examiner, Moderator, Lecturer or
      Invigilator keeps its label and loses the rest; with nothing after the label, the next
      line goes too when it's only a name.
    - Titled names anywhere ("Prof A. B. Name", "Dr Name", "PROF J SMITH").
    """
    lines = text.split("\n")
    out: list[str] = []
    redact_next = False
    for line in lines:
        if redact_next and _is_name_only(line):
            out.append(REDACTED)
            redact_next = False
            continue
        redact_next = False
        labelled = LABEL_LINE.match(line)
        if labelled is not None:
            if labelled.group(2).strip():
                line = f"{labelled.group(1)}{REDACTED}"
            else:
                redact_next = True
        out.append(line)
    redacted = "\n".join(out)
    redacted = STAFF_NAME_CAPS.sub(REDACTED, redacted)
    return STAFF_NAME.sub(REDACTED, redacted)


# --- the prompt and the image -----------------------------------------------------------

# Pixels across: enough for small right-margin marks (spike S2).
RENDER_WIDTH = 1600
PROMPT_VERSION = 2
TRANSCRIPTION_SYSTEM = (
    "You transcribe one page of a university test paper into plain text for software that "
    "splits papers into questions and counts their marks. Copy the printed text faithfully, top "
    "to bottom. Keep every question number and label exactly as printed (Question 3, 3.2, a), "
    "(ii)). Marks are the most important thing on the page: they are usually printed at the "
    "right margin, in brackets ((5), [10], (2 marks)), on the part's line or just below it, and "
    "they are easy to miss. Look along the right margin for each part and put its marks at the "
    "end of that part's line, exactly as printed; never drop or move one. Keep tables as rows of "
    "text. For a figure or diagram write [figure: a few words]. Leave out handwriting, stamps "
    "and blank answer lines. Reply with the text only."
)


def transcription_messages(page_number: int, image: Image) -> list[Message]:
    return [system(TRANSCRIPTION_SYSTEM), user(f"Page {page_number}.", image)]


def _png(image: PILImage.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def render_page(content_type: str, data: bytes, page_number: int) -> bytes:
    """The page as a PNG ``RENDER_WIDTH`` pixels wide (an image is its own single page, only
    ever scaled down)."""
    if content_type == "application/pdf":
        document = pdfium.PdfDocument(data)
        try:
            page = document[page_number - 1]
            bitmap = page.render(scale=RENDER_WIDTH / page.get_width())
            return _png(bitmap.to_pil())
        finally:
            document.close()
    if page_number != 1:
        raise ValueError("An image has one page.")
    with PILImage.open(io.BytesIO(data)) as opened:
        image = opened.convert("RGB")
    if image.width > RENDER_WIDTH:
        height = round(image.height * RENDER_WIDTH / image.width)
        image = image.resize((RENDER_WIDTH, height), PILImage.Resampling.LANCZOS)
    return _png(image)


# --- status and queueing ----------------------------------------------------------------

Status = Literal["idle", "queued", "running", "failed"]
ALREADY = "This paper is already being transcribed."
FAILED = "Transcription stopped. Try again to continue where it stopped."
BLOCKED: dict[BlockReason, str] = {
    "ai_off": "AI is turned off for this paper. Turn it on to transcribe its scanned pages.",
    "own_script": "This is your own script. It's never sent to AI.",
    "details_missing": (
        "Add the year and sitting first, and leave out any page with someone's answers, "
        "marks or name."
    ),
    "nothing_to_do": "No scanned pages are left to transcribe.",
}


async def _check_paper(
    session: AsyncSession, material_id: uuid.UUID, *, user_id: uuid.UUID
) -> None:
    found = await session.scalar(
        select(PastPaper.material_id).where(
            PastPaper.material_id == material_id, PastPaper.user_id == user_id
        )
    )
    if found is None:
        raise NotFound("Past paper")


async def _latest_job(
    session: AsyncSession, material_id: uuid.UUID, *, user_id: uuid.UUID
) -> Job | None:
    return await session.scalar(
        select(Job)
        .where(
            Job.user_id == user_id,
            Job.kind == TRANSCRIBE_PAGES,
            Job.payload["material_id"].astext == str(material_id),
        )
        # A pending job first, else the one that ended last.
        .order_by(
            Job.status.in_(("queued", "running")).desc(),
            Job.finished_at.desc().nulls_last(),
            Job.created_at.desc(),
        )
        .limit(1)
        .execution_options(populate_existing=True)
    )


def _job_error(job: Job) -> str:
    """The failure in words safe to show: a ``JobError``'s message, else a general one."""
    kind, _, message = (job.last_error or "").partition(": ")
    return message if kind == "JobError" and message else FAILED


async def transcription_status(
    session: AsyncSession, material_id: uuid.UUID, *, user_id: uuid.UUID
) -> TranscriptionOut:
    """``NotFound`` unless the material is the user's and a past paper."""
    await _check_paper(session, material_id, user_id=user_id)
    needed = await transcribable_pages(session, material_id, user_id=user_id)
    blocked = None if needed else await transcription_block(session, material_id, user_id=user_id)
    done = list(
        await session.scalars(
            select(PageTranscription.page_number)
            .join(
                PastPaper,
                (PastPaper.material_id == PageTranscription.material_id)
                & (PastPaper.user_id == PageTranscription.user_id),
            )
            .where(
                PageTranscription.material_id == material_id,
                PageTranscription.user_id == user_id,
                # A page left out after it was transcribed no longer counts.
                ~(PageTranscription.page_number == PastPaper.excluded_pages.any_()),
            )
            .order_by(PageTranscription.page_number)
        )
    )
    job = await _latest_job(session, material_id, user_id=user_id)
    status: Status = "idle"
    error = None
    if job is not None and job.status in ("queued", "running"):
        status = "queued" if job.status == "queued" else "running"
    elif job is not None and job.status == "failed":
        status, error = "failed", _job_error(job)
    return TranscriptionOut(
        pages_needed=needed, pages_done=done, blocked=blocked, status=status, error=error
    )


async def queue_transcription(
    session: AsyncSession, material_id: uuid.UUID, *, user_id: uuid.UUID
) -> TranscriptionOut:
    """Queue the job. ``Conflict`` while one is queued or running for this paper (the
    database's one-pending-transcription index decides); ``Invalid`` with the reason when
    no page may be sent."""
    await _check_paper(session, material_id, user_id=user_id)
    needed = await transcribable_pages(session, material_id, user_id=user_id)
    if not needed:
        reason = await transcription_block(session, material_id, user_id=user_id)
        raise Invalid(BLOCKED[reason or "nothing_to_do"])
    material = await session.scalar(
        select(Material).where(Material.id == material_id, Material.user_id == user_id)
    )
    assert material is not None
    try:
        async with session.begin_nested():
            queue.enqueue(
                session,
                TRANSCRIBE_PAGES,
                {"material_id": str(material_id), "module_id": str(material.module_id)},
                user_id=user_id,
            )
    except IntegrityError:
        raise Conflict(ALREADY) from None
    await session.commit()
    return await transcription_status(session, material_id, user_id=user_id)
