"""Find a past paper's questions from the command line, with the app's own job (ADR 0037).

    uv run python -m app.past_papers.parse --list
    uv run python -m app.past_papers.parse --material <id> [--dry-run]

It works as the local user (``LOCAL_USER_EMAIL``) on the database in ``DATABASE_URL``.

- ``--list``: each past paper's id, year, sitting, parse status, question count, pages still
  waiting for a transcription, and why it can't be parsed now (a short code, or "-").
  Counts and flags only: no titles.
- ``--dry-run``: how many pages and characters would be sent (or why nothing would). Never
  the text. Nothing is sent or written.
- Otherwise: a ``parse_paper`` job is created already claimed (so a running worker leaves it
  alone) and run here, exactly as the worker would run it. It prints the questions found, the
  checks by kind and the AI calls by purpose, model and outcome. Never question text, anchors
  or page contents.
"""

import argparse
import asyncio
import logging
import sys
import uuid
from collections import Counter
from typing import TextIO

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.client import set_llm_client
from app.ai.sources import paper_pages_for_prompt, untranscribed_pages
from app.core import clock
from app.core.config import get_settings
from app.core.db import get_engine, get_sessionmaker
from app.jobs import queue
from app.jobs.context import JobContext, JobError
from app.jobs.kinds import PARSE_PAPER
from app.jobs.tasks import parse_paper
from app.models import AIUsage, Job, Material, PastPaper, PastQuestion, User
from app.services.errors import NotFound
from app.services.past_papers import questions
from app.storage.local import get_storage

# parse_block's words as short codes, for a table.
BLOCK_CODES = {
    questions.OWN_SCRIPT: "own_script",
    questions.AI_OFF: "ai_off",
    questions.DETAILS: "details_missing",
    questions.TRANSCRIBE: "transcribe_first",
    questions.CONFIRMED: "confirmed",
}


async def _user_id(session: AsyncSession) -> uuid.UUID:
    email = get_settings().local_user_email
    user_id = await session.scalar(select(User.id).where(User.email == email))
    if user_id is None:
        raise SystemExit(f"No local user {email}. Run `npm run db:seed`.")
    return user_id


def _code(words: str | None) -> str:
    return "-" if words is None else BLOCK_CODES.get(words, "blocked")


async def list_papers(session: AsyncSession, user_id: uuid.UUID, out: TextIO) -> None:
    count = (
        select(func.count())
        .where(PastQuestion.material_id == Material.id, PastQuestion.user_id == user_id)
        .scalar_subquery()
    )
    rows = (
        await session.execute(
            select(Material.id, PastPaper.year, PastPaper.sitting, PastPaper.parse_status, count)
            .join(
                PastPaper,
                (PastPaper.material_id == Material.id) & (PastPaper.user_id == Material.user_id),
            )
            .where(Material.user_id == user_id)
            .order_by(PastPaper.year.nulls_last(), PastPaper.sitting, Material.created_at)
        )
    ).all()
    print("id\tyear\tsitting\tparse_status\tquestions\tto_transcribe\tblocked", file=out)
    for material_id, year, sitting, status, n in rows:
        waiting = await untranscribed_pages(session, material_id, user_id=user_id)
        blocked = await questions.parse_block(session, material_id, user_id=user_id)
        values = [material_id, year, sitting, status, n, len(waiting), _code(blocked)]
        print("\t".join("-" if v is None else str(v) for v in values), file=out)


async def dry_run(
    session: AsyncSession, material_id: uuid.UUID, user_id: uuid.UUID, out: TextIO
) -> None:
    try:
        blocked = await questions.parse_block(session, material_id, user_id=user_id)
    except NotFound:
        raise SystemExit("Not one of your past papers.") from None
    if blocked is not None:
        print(f"Would send nothing ({_code(blocked)}).", file=out)
        return
    _, pages = await paper_pages_for_prompt(session, material_id, user_id=user_id)
    sent = [p for p in pages if p.text.strip()]
    chars = sum(len(p.text) for p in sent)
    noun = "page" if len(sent) == 1 else "pages"
    print(f"Would send {len(sent)} {noun}, {chars} characters.", file=out)


async def parse(
    session: AsyncSession, material_id: uuid.UUID, user_id: uuid.UUID, out: TextIO
) -> None:
    now = clock.now()
    # Claimed from the start, so a running worker never picks it up too.
    job = Job(
        user_id=user_id,
        kind=PARSE_PAPER,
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
        await parse_paper.run(ctx)
    except Exception as exc:
        await session.rollback()
        await queue.fail(session, job, f"{type(exc).__name__}: {exc}", clock.now(), give_up=True)
        message = str(exc) if isinstance(exc, JobError) else type(exc).__name__
        await parse_paper.on_failure(ctx, message, retrying=False)
        print(f"Stopped: {message}", file=out)
    else:
        await queue.complete(session, job, clock.now())
    view = await questions.questions_view(session, material_id, user_id=user_id)
    parents = {q.parent_id for q in view.questions}
    leaves = [q for q in view.questions if q.id not in parents]
    print(
        f"Questions: {len(view.questions)} ({len(leaves)} with marks), status {view.parse_status}",
        file=out,
    )
    kinds = Counter(c.kind for c in view.checks)
    print(
        "Checks: " + (", ".join(f"{k} {n}" for k, n in sorted(kinds.items())) or "none"), file=out
    )
    usage = await session.execute(
        select(AIUsage.purpose, AIUsage.provider, AIUsage.model, AIUsage.outcome, func.count())
        .where(AIUsage.user_id == user_id, AIUsage.job_id == job.id)
        .group_by(AIUsage.purpose, AIUsage.provider, AIUsage.model, AIUsage.outcome)
        .order_by(AIUsage.purpose, AIUsage.provider, AIUsage.model, AIUsage.outcome)
    )
    for purpose, provider, model, outcome, n in usage:
        print(f"  {purpose} {provider}/{model} {outcome}: {n}", file=out)


async def main(argv: list[str] | None = None, out: TextIO = sys.stdout) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--list", action="store_true", help="list past papers (no titles)")
    parser.add_argument("--material", type=uuid.UUID, help="the past paper's material id")
    parser.add_argument("--dry-run", action="store_true", help="only count what would be sent")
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
                await parse(session, args.material, user_id, out)
    finally:
        set_llm_client(None)
        await get_engine().dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    asyncio.run(main())
