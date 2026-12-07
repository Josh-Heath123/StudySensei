"""Transcribe a past paper's scanned pages from the command line, with the app's own job.

    uv run python -m app.past_papers.transcribe --list
    uv run python -m app.past_papers.transcribe --material <id> [--dry-run]

It works as the local user (``LOCAL_USER_EMAIL``) on the database in ``DATABASE_URL``.

- ``--list``: each past paper's id, year, sitting, own-script flag, AI switch, page count,
  scanned-page count and how many pages are left out. Counts and flags only: no titles.
- ``--dry-run``: the page numbers that would be sent (or why none would). Nothing is sent
  or written.
- Otherwise: a ``transcribe_pages`` job is created already claimed (so a running worker
  leaves it alone) and run here, exactly as the worker would run it. It prints the pages
  transcribed and the AI calls by model and outcome. Transcriptions stay in the database;
  nothing of their text is printed.
"""

import argparse
import asyncio
import logging
import sys
import uuid
from typing import TextIO

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.client import set_llm_client
from app.ai.sources import transcribable_pages, transcription_block
from app.core import clock
from app.core.config import get_settings
from app.core.db import get_engine, get_sessionmaker
from app.jobs import queue
from app.jobs.context import JobContext, JobError
from app.jobs.kinds import TRANSCRIBE_PAGES
from app.jobs.tasks import transcribe_pages
from app.models import AIUsage, Job, Material, MaterialPage, PageTranscription, PastPaper, User
from app.services.errors import NotFound
from app.storage.local import get_storage


async def _user_id(session: AsyncSession) -> uuid.UUID:
    email = get_settings().local_user_email
    user_id = await session.scalar(select(User.id).where(User.email == email))
    if user_id is None:
        raise SystemExit(f"No local user {email}. Run `npm run db:seed`.")
    return user_id


async def list_papers(session: AsyncSession, user_id: uuid.UUID, out: TextIO) -> None:
    scanned = (
        select(func.count())
        .where(
            MaterialPage.material_id == Material.id,
            MaterialPage.user_id == user_id,
            MaterialPage.is_scanned.is_(True),
        )
        .scalar_subquery()
    )
    rows = await session.execute(
        select(
            Material.id,
            PastPaper.year,
            PastPaper.sitting,
            PastPaper.own_submission,
            Material.allow_ai,
            Material.page_count,
            scanned,
            func.cardinality(PastPaper.excluded_pages),
        )
        .join(
            PastPaper,
            (PastPaper.material_id == Material.id) & (PastPaper.user_id == Material.user_id),
        )
        .where(Material.user_id == user_id)
        .order_by(PastPaper.year.nulls_last(), PastPaper.sitting, Material.created_at)
    )
    print("id\tyear\tsitting\town_script\tallow_ai\tpages\tscanned\tleft_out", file=out)
    for row in rows:
        print("\t".join("-" if value is None else str(value) for value in row), file=out)


async def dry_run(
    session: AsyncSession, material_id: uuid.UUID, user_id: uuid.UUID, out: TextIO
) -> None:
    pages = await transcribable_pages(session, material_id, user_id=user_id)
    if pages:
        noun = "page" if len(pages) == 1 else "pages"
        print(f"Would send {len(pages)} {noun}: {', '.join(map(str, pages))}", file=out)
        return
    try:
        reason = await transcription_block(session, material_id, user_id=user_id)
    except NotFound:
        raise SystemExit("Not one of your past papers.") from None
    print(f"Would send nothing ({reason}).", file=out)


async def transcribe(
    session: AsyncSession, material_id: uuid.UUID, user_id: uuid.UUID, out: TextIO
) -> None:
    now = clock.now()
    # Claimed from the start, so a running worker never picks it up too.
    job = Job(
        user_id=user_id,
        kind=TRANSCRIBE_PAGES,
        payload={"material_id": str(material_id)},
        status="running",
        locked_at=now,
        attempts=1,
        max_attempts=1,
        run_after=now,
    )
    session.add(job)
    await session.commit()
    session.expunge(job)
    ctx = JobContext(session, job, get_storage())
    try:
        await transcribe_pages.run(ctx)
    except Exception as exc:
        await session.rollback()
        await queue.fail(session, job, f"{type(exc).__name__}: {exc}", clock.now(), give_up=True)
        message = str(exc) if isinstance(exc, JobError) else type(exc).__name__
        print(f"Stopped: {message}", file=out)
    else:
        await queue.complete(session, job, clock.now())
    done = await session.scalar(
        select(func.count()).where(
            PageTranscription.material_id == material_id, PageTranscription.user_id == user_id
        )
    )
    print(f"Pages transcribed (in all): {done}", file=out)
    usage = await session.execute(
        select(AIUsage.provider, AIUsage.model, AIUsage.outcome, func.count())
        .where(AIUsage.user_id == user_id, AIUsage.job_id == job.id)
        .group_by(AIUsage.provider, AIUsage.model, AIUsage.outcome)
        .order_by(AIUsage.provider, AIUsage.model, AIUsage.outcome)
    )
    for provider, model, outcome, count in usage:
        print(f"  {provider}/{model} {outcome}: {count}", file=out)


async def main(argv: list[str] | None = None, out: TextIO = sys.stdout) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--list", action="store_true", help="list past papers (no titles)")
    parser.add_argument("--material", type=uuid.UUID, help="the past paper's material id")
    parser.add_argument("--dry-run", action="store_true", help="only print the pages to send")
    args = parser.parse_args(argv)
    if not args.list and args.material is None:
        parser.error("give --list or --material")
    try:
        async with get_sessionmaker()() as session:
            user_id = await _user_id(session)
            if args.list:
                await list_papers(session, user_id, out)
            elif args.dry_run:
                await dry_run(session, args.material, user_id, out)
            else:
                await transcribe(session, args.material, user_id, out)
    finally:
        set_llm_client(None)
        await get_engine().dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    asyncio.run(main())
