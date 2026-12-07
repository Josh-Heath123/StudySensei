"""Transcribe a past paper's scanned pages with a vision model (ADR 0034).

Queued from Paper details ("Transcribe N pages") and by the ``app.past_papers.transcribe`` CLI.
Which pages go is ``app.ai.sources.transcribable_pages``, checked again for each page just
before its call: a page left out (or transcribed) meanwhile is skipped, and the job stops when
the paper no longer qualifies (AI off, own script ticked, kind changed, deleted).

Each page is one ``complete_text`` call on the ``vision`` role with the page image and
``TRANSCRIPTION_SYSTEM``, and its reply is stored at once (after ``redact_text`` and
``scrub_text``), so a failed or stopped job keeps what it finished and a re-run continues.

Cost is bounded like a topic extraction (ADR 0007): at most ``TRANSCRIBE_MAX_PAGES`` pages per
run, and a ``CallBudget`` of one call per page plus a few spare across the job's retries;
requests turned away before running don't count (ADR 0008).
"""

import asyncio
import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.ai.client import CallBudget, get_llm_client
from app.ai.errors import AICallLimitReached
from app.ai.messages import Image
from app.ai.redaction import redact_text
from app.ai.sources import scrub_text, transcribable_pages, transcription_block
from app.ai.usage import job_calls
from app.core.config import get_settings
from app.jobs.context import JobContext, JobError
from app.models import Material, PageTranscription
from app.services.errors import NotFound
from app.services.past_papers.transcription import (
    PROMPT_VERSION,
    render_page,
    transcription_messages,
)
from app.storage.base import blob_key

PURPOSE = "past_paper_transcribe"
# Calls allowed beyond one per page: a retry or a fallback after a failure.
SPARE_CALLS = 3
LIMIT = "Stopped after {limit} AI calls for this paper. Try again to continue where it stopped."
BUSY = (
    "The AI providers were too busy to read these pages ({count} requests turned away). "
    "Try again later: it continues where it stopped."
)
LOST = "The paper's file is missing, so its pages can't be read. Upload it again."
# The paper itself no longer qualifies: stop rather than skip page by page.
STOP = ("ai_off", "own_script", "details_missing")


def _material_id(ctx: JobContext) -> uuid.UUID:
    return uuid.UUID(str(ctx.job.payload["material_id"]))


async def _qualifies(ctx: JobContext, material_id: uuid.UUID, page: int) -> bool | None:
    """True if ``page`` may go now; False to skip it; None to stop the job."""
    user_id = ctx.job.user_id
    if page in await transcribable_pages(ctx.session, material_id, user_id=user_id):
        return True
    try:
        reason = await transcription_block(ctx.session, material_id, user_id=user_id)
    except NotFound:
        return None  # deleted, or no longer a past paper
    return None if reason in STOP else False


def _read(ctx: JobContext, key: str) -> bytes:
    with ctx.storage.open(key) as stream:
        return stream.read()


async def run(ctx: JobContext) -> None:
    material_id, user_id = _material_id(ctx), ctx.job.user_id
    settings = get_settings()
    pages = await transcribable_pages(ctx.session, material_id, user_id=user_id)
    material = await ctx.session.scalar(
        select(Material).where(Material.id == material_id, Material.user_id == user_id)
    )
    if not pages or material is None:
        return
    pages = pages[: settings.transcribe_max_pages]
    module_id, content_type = material.module_id, material.content_type
    try:
        data = await asyncio.to_thread(_read, ctx, blob_key(user_id, material.sha256))
    except FileNotFoundError:
        raise JobError(LOST, retry=False) from None
    spent = await job_calls(ctx.session, ctx.job.id, user_id=user_id)
    await ctx.session.commit()
    budget = CallBudget(
        limit=len(pages) + SPARE_CALLS,
        job_id=ctx.job.id,
        used=spent.ran,
        max_repairs=0,
        turned_away=spent.turned_away,
        turned_away_limit=settings.topic_max_turned_away,
    )
    client = get_llm_client()

    for page in pages:
        go = await _qualifies(ctx, material_id, page)
        await ctx.session.commit()  # no transaction open during the call
        if go is None:
            return
        if not go:
            continue
        png = await asyncio.to_thread(render_page, content_type, data, page)
        try:
            result = await client.complete_text_result(
                "vision",
                transcription_messages(page, Image(png)),
                purpose=PURPOSE,
                user_id=user_id,
                budget=budget,
            )
        except AICallLimitReached as exc:
            message = (
                BUSY.format(count=budget.turned_away)
                if exc.busy
                else LIMIT.format(limit=budget.limit)
            )
            raise JobError(message, retry=False) from exc
        # Checked again: AI may have been turned off, or the page left out, while it was read.
        go = await _qualifies(ctx, material_id, page)
        if go is None:
            return
        if not go:
            continue
        await ctx.session.execute(
            insert(PageTranscription)
            .values(
                material_id=material_id,
                page_number=page,
                user_id=user_id,
                module_id=module_id,
                text=scrub_text(redact_text(result.value.strip())),
                model=result.route.key[:120],
                prompt_version=PROMPT_VERSION,
            )
            .on_conflict_do_nothing(index_elements=["material_id", "page_number"])
        )
        await ctx.session.commit()
