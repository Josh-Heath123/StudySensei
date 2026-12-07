"""A past paper's questions as AI found them, and queueing a parse (ADR 0037).

- **parse_block:** why a paper can't be parsed now, in plain words, or None. The job checks it
  too. In order: an own script, AI off, no year or sitting, a page still waiting for its
  transcription, questions already confirmed.
- **questions_view:** the paper's questions in order (never their anchors), the parse's state
  and the checks, worked out on read (``parsing.checks``).
- **queue_parse:** queue the job; the one-pending-parse index makes a second request a 409.
"""

import uuid
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.sources import paper_pages_for_prompt, untranscribed_pages
from app.jobs import queue
from app.jobs.kinds import PARSE_PAPER
from app.models import Job, Material, PastPaper, PastQuestion, PastQuestionTopic, Topic
from app.schemas.past_papers import (
    CheckOut,
    ParseJobStatus,
    QuestionOut,
    QuestionsOut,
    QuestionTopicOut,
)
from app.services.errors import Conflict, Invalid, NotFound
from app.services.past_papers.parsing import QuestionFacts, checks, leaf_marks

ALREADY = "This paper's questions are already being found."
FAILED = "Finding questions stopped. Try again."
OWN_SCRIPT = "This is your own script. It's never sent to AI."
AI_OFF = "AI is turned off for this paper. Turn it on to find its questions."
DETAILS = "Add the year and sitting first."
TRANSCRIBE = "Transcribe its scanned pages first."
CONFIRMED = "Its questions are already confirmed."


async def _paper(
    session: AsyncSession, material_id: uuid.UUID, *, user_id: uuid.UUID
) -> tuple[PastPaper, Material]:
    row = (
        await session.execute(
            select(PastPaper, Material)
            .join(
                Material,
                (Material.id == PastPaper.material_id) & (Material.user_id == PastPaper.user_id),
            )
            .where(PastPaper.material_id == material_id, PastPaper.user_id == user_id)
            .execution_options(populate_existing=True)
        )
    ).first()
    if row is None:
        raise NotFound("Past paper")
    return row[0], row[1]


async def parse_block(
    session: AsyncSession, material_id: uuid.UUID, *, user_id: uuid.UUID
) -> str | None:
    """``NotFound`` unless the material is the user's past paper."""
    paper, material = await _paper(session, material_id, user_id=user_id)
    if paper.own_submission:
        return OWN_SCRIPT
    if not material.allow_ai:
        return AI_OFF
    if paper.year is None or paper.sitting is None:
        return DETAILS
    if await untranscribed_pages(session, material_id, user_id=user_id):
        return TRANSCRIBE
    confirmed = await session.scalar(
        select(PastQuestion.id)
        .where(
            PastQuestion.material_id == material_id,
            PastQuestion.user_id == user_id,
            PastQuestion.status == "confirmed",
        )
        .limit(1)
    )
    if confirmed is not None or paper.parse_status == "confirmed":
        return CONFIRMED
    return None


async def _latest_job(
    session: AsyncSession, material_id: uuid.UUID, *, user_id: uuid.UUID
) -> Job | None:
    return await session.scalar(
        select(Job)
        .where(
            Job.user_id == user_id,
            Job.kind == PARSE_PAPER,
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


def _job_status(job: Job | None) -> ParseJobStatus:
    if job is None:
        return "idle"
    if job.status in ("queued", "running"):
        return "queued" if job.status == "queued" else "running"
    return "failed" if job.status == "failed" else "idle"


async def page_texts(
    session: AsyncSession, material_id: uuid.UUID, *, user_id: uuid.UUID
) -> dict[int, str]:
    """The paper's page texts as they're sent (left-out pages gone); empty when AI can't
    read it now (the checks that need text then say nothing)."""
    try:
        _, pages = await paper_pages_for_prompt(session, material_id, user_id=user_id)
    except (Invalid, NotFound):
        return {}
    return {p.page_number: p.text for p in pages}


async def questions_view(
    session: AsyncSession, material_id: uuid.UUID, *, user_id: uuid.UUID
) -> QuestionsOut:
    """``NotFound`` unless the material is the user's past paper."""
    paper, _ = await _paper(session, material_id, user_id=user_id)
    blocked = await parse_block(session, material_id, user_id=user_id)
    rows = list(
        await session.scalars(
            select(PastQuestion)
            .where(PastQuestion.material_id == material_id, PastQuestion.user_id == user_id)
            .order_by(PastQuestion.position, PastQuestion.number)
        )
    )
    topics: dict[uuid.UUID, list[QuestionTopicOut]] = defaultdict(list)
    for question_id, topic_id, name, rank in await session.execute(
        select(
            PastQuestionTopic.question_id,
            PastQuestionTopic.topic_id,
            Topic.name,
            PastQuestionTopic.rank,
        )
        .join(
            Topic,
            (Topic.id == PastQuestionTopic.topic_id) & (Topic.user_id == PastQuestionTopic.user_id),
        )
        .join(PastQuestion, PastQuestion.id == PastQuestionTopic.question_id)
        .where(PastQuestion.material_id == material_id, PastQuestionTopic.user_id == user_id)
        .order_by(PastQuestionTopic.rank)
    ):
        topics[question_id].append(QuestionTopicOut(topic_id=topic_id, name=name, rank=rank))

    numbers = {q.id: q.number for q in rows}
    facts = [
        QuestionFacts(
            q.number,
            numbers.get(q.parent_id) if q.parent_id else None,
            float(q.marks) if q.marks is not None else None,
            q.page,
            q.anchor,
            len(topics[q.id]),
            q.no_good_topic,
        )
        for q in rows
    ]
    job = await _latest_job(session, material_id, user_id=user_id)
    status = _job_status(job)
    repeats: list[str] = []
    if job is not None and job.status == "succeeded":
        repeats = [str(n) for n in (job.payload or {}).get("repeats", [])]
    printed = float(paper.printed_total) if paper.printed_total is not None else None
    ai_total = float(paper.ai_total) if paper.ai_total is not None else None
    found = (
        checks(
            facts,
            printed_total=printed,
            ai_total=ai_total,
            pages=await page_texts(session, material_id, user_id=user_id),
            repeats=repeats,
        )
        if rows
        else []
    )
    error = paper.parse_error
    if status == "failed" and error is None:
        error = FAILED
    return QuestionsOut(
        parse_status=paper.parse_status,
        parse_error=error if status == "failed" or paper.parse_status == "failed" else None,
        parse_model=paper.parse_model,
        job=status,
        blocked=blocked,
        printed_total=printed,
        ai_total=ai_total,
        marks_sum=leaf_marks(facts),
        questions=[
            QuestionOut(
                id=q.id,
                number=q.number,
                parent_id=q.parent_id,
                marks=float(q.marks) if q.marks is not None else None,
                page=q.page,
                type=q.type,
                status=q.status,
                source=q.source,
                no_good_topic=q.no_good_topic,
                topics=topics[q.id],
            )
            for q in rows
        ],
        checks=[
            CheckOut(
                kind=c.kind,
                level=c.level,
                numbers=c.numbers,
                pages=c.pages,
                leaf_total=c.leaf_total,
                expected=c.expected,
                source=c.source,
            )
            for c in found
        ],
    )


async def queue_parse(
    session: AsyncSession, material_id: uuid.UUID, *, user_id: uuid.UUID
) -> QuestionsOut:
    """Queue the job. ``Conflict`` while one is queued or running for this paper (the
    database's one-pending-parse index decides); ``Invalid`` with the reason when it can't be
    parsed now."""
    blocked = await parse_block(session, material_id, user_id=user_id)
    if blocked is not None:
        raise Invalid(blocked)
    _, material = await _paper(session, material_id, user_id=user_id)
    try:
        async with session.begin_nested():
            queue.enqueue(
                session,
                PARSE_PAPER,
                {"material_id": str(material_id), "module_id": str(material.module_id)},
                user_id=user_id,
            )
    except IntegrityError:
        raise Conflict(ALREADY) from None
    await session.commit()
    return await questions_view(session, material_id, user_id=user_id)
