"""Find and classify a past paper's questions (ADR 0037; from spike S2, ADR 0032).

Queued from Paper details ("Find questions") and by the ``app.past_papers.parse`` CLI, once
``parse_block`` has nothing to say: the student's past paper, AI on, not an own script, year
and sitting set, no page still waiting for its transcription, no confirmed questions.

1. **Segmentation A** on the ``long`` role: the whole paper from ``paper_pages_for_prompt``.
2. **Segmentation B**, page by page on the ``smart`` role, only when A gives no valid reply
   (after its repair), is refused, or is cut off.
3. ``build_questions``: full numbers, inferred parents, repeats dropped (kept on the job's
   payload for the ``duplicate_number`` check).
4. **Classification C1** on the ``long`` role: every leaf number and the module's topics coded
   t1…tn; up to 3 known codes become ranks 1 to 3 (unknown ones are dropped), and the type.
5. In one transaction: the paper's draft AI questions are replaced, and the paper is marked
   ``needs_review`` with ``parse_model`` and ``ai_total``.

``paper_pages_for_prompt`` is called again just before each AI call: if the paper no longer
qualifies (AI off, own script, gone), the job stops without saving. No transaction is open
during a call. Cost is bounded like a transcription: a ``CallBudget`` of A + C1 + one call per
page for B + 3 spare; requests turned away don't count (ADR 0008), and a busy hour waits.
"""

import uuid
from decimal import Decimal

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.client import CallBudget, get_llm_client
from app.ai.errors import AICallLimitReached, AIInvalidOutput, AIRequestFailed, AITruncated
from app.ai.sources import paper_pages_for_prompt
from app.ai.usage import job_calls
from app.core.config import get_settings
from app.jobs.context import JobContext, JobError
from app.models import Job, PastPaper, PastQuestion, PastQuestionTopic, Topic
from app.schemas.past_papers import (
    PageSegmentation,
    PaperClassification,
    QuestionType,
    Segmentation,
    SegmentedPart,
)
from app.services.errors import Invalid, NotFound
from app.services.past_papers.parsing import (
    Built,
    TopicOption,
    TopicRow,
    build_questions,
    known_codes,
    normalise,
    topic_codes,
)
from app.services.past_papers.prompts import (
    PageText,
    page_segmentation_messages,
    paper_classification_messages,
    segmentation_messages,
)
from app.services.past_papers.questions import parse_block

PURPOSE_SEGMENT = "past_paper_segment"
PURPOSE_SEGMENT_PAGE = "past_paper_segment_page"
PURPOSE_CLASSIFY = "past_paper_classify"
SPARE_CALLS = 3
MAX_MODEL = 120

LIMIT = "Stopped after {limit} AI calls for this paper. Try again."
BUSY = "The AI providers were too busy ({count} requests turned away). Try again later."
NOTHING = "No questions were found on this paper."
NO_TEXT = "None of this paper's pages has any text to read."
SEGMENT_FAILED = "The AI couldn't split this paper into questions. Try again."
CLASSIFY_FAILED = "The AI couldn't match these questions to your topics. Try again."


def _material_id(ctx: JobContext) -> uuid.UUID:
    return uuid.UUID(str(ctx.job.payload["material_id"]))


class Parse:
    def __init__(self, ctx: JobContext, budget: CallBudget) -> None:
        self.ctx = ctx
        self.session: AsyncSession = ctx.session
        self.material_id = _material_id(ctx)
        self.user_id = ctx.job.user_id
        self.budget = budget
        self.client = get_llm_client()

    async def pages(self) -> list[PageText]:
        """The paper's pages as they may be sent now; stops the job if it no longer may."""
        try:
            _, pages = await paper_pages_for_prompt(
                self.session, self.material_id, user_id=self.user_id
            )
        except (Invalid, NotFound) as exc:
            raise JobError(str(exc), retry=False) from exc
        finally:
            await self.session.commit()  # no transaction open during the call
        return [PageText(p.page_number, p.text) for p in pages if p.text.strip()]

    def _limit(self, exc: AICallLimitReached) -> JobError:
        message = (
            BUSY.format(count=self.budget.turned_away)
            if exc.busy
            else LIMIT.format(limit=self.budget.limit)
        )
        return JobError(message, retry=False)

    async def segment(self) -> tuple[Segmentation, str]:
        pages = await self.pages()
        if not pages:
            raise JobError(NO_TEXT, retry=False)
        try:
            result = await self.client.complete_json_result(
                "long",
                segmentation_messages(pages),
                Segmentation,
                purpose=PURPOSE_SEGMENT,
                user_id=self.user_id,
                budget=self.budget,
            )
            return result.value, result.route.key
        except AICallLimitReached as exc:
            raise self._limit(exc) from exc
        except (AIInvalidOutput, AIRequestFailed, AITruncated):
            pass  # A failed twice: B, page by page
        return await self.segment_by_page()

    async def segment_by_page(self) -> tuple[Segmentation, str]:
        parts: list[SegmentedPart] = []
        total: float | None = None
        last: str | None = None
        parent: str | None = None
        models: list[str] = []
        numbers = [p.number for p in await self.pages()]
        for number in numbers:
            # Checked again before each call: a page left out meanwhile is skipped.
            page = next((p for p in await self.pages() if p.number == number), None)
            if page is None:
                continue
            try:
                result = await self.client.complete_json_result(
                    "smart",
                    page_segmentation_messages(page, last_number=last, open_parent=parent),
                    PageSegmentation,
                    purpose=PURPOSE_SEGMENT_PAGE,
                    user_id=self.user_id,
                    budget=self.budget,
                )
            except AICallLimitReached as exc:
                raise self._limit(exc) from exc
            except (AIInvalidOutput, AIRequestFailed, AITruncated) as exc:
                raise JobError(SEGMENT_FAILED, retry=False) from exc
            reply = result.value
            parts += reply.questions
            total = total if total is not None else reply.total_marks
            last, parent = reply.last_number or last, reply.open_parent
            if result.route.key not in models:
                models.append(result.route.key)
        return Segmentation(total_marks=total, questions=parts), ",".join(models)

    async def classify(
        self, built: Built, by_code: dict[str, uuid.UUID], options: list[TopicOption]
    ) -> tuple[dict[str, tuple[list[uuid.UUID], QuestionType]], str | None, int]:
        """Each leaf's topics (best first) and type; the classifier's route; unknown codes."""
        parents = {q.parent for q in built.questions}
        leaves = [q.number for q in built.questions if q.number not in parents]
        if not leaves or not options:
            return {}, None, 0
        pages = await self.pages()
        try:
            result = await self.client.complete_json_result(
                "long",
                paper_classification_messages(pages, leaves, options),
                PaperClassification,
                purpose=PURPOSE_CLASSIFY,
                user_id=self.user_id,
                budget=self.budget,
            )
        except AICallLimitReached as exc:
            raise self._limit(exc) from exc
        except (AIInvalidOutput, AIRequestFailed, AITruncated) as exc:
            raise JobError(CLASSIFY_FAILED, retry=False) from exc
        wanted = set(leaves)
        out: dict[str, tuple[list[uuid.UUID], QuestionType]] = {}
        unknown = 0
        for answer in result.value.questions:
            number = normalise(answer.number)
            if number not in wanted or number in out:
                continue
            topics, dropped = known_codes(answer.topics, by_code)
            unknown += dropped
            out[number] = (topics, answer.type)
        return out, result.route.key, unknown


async def _topic_options(
    session: AsyncSession, module_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[list[TopicOption], dict[str, uuid.UUID]]:
    rows = await session.execute(
        select(Topic.id, Topic.name, Topic.parent_id, Topic.position).where(
            Topic.module_id == module_id, Topic.user_id == user_id
        )
    )
    return topic_codes(TopicRow(*row) for row in rows)


async def _save(
    ctx: JobContext,
    paper: PastPaper,
    built: Built,
    classified: dict[str, tuple[list[uuid.UUID], QuestionType]],
    *,
    model: str,
    ai_total: float | None,
    unknown_codes: int,
) -> None:
    """Replace the paper's draft AI questions in one transaction. The repeats dropped and the
    unknown topic codes go on the job (numbers and counts only)."""
    session, user_id = ctx.session, ctx.job.user_id
    await session.execute(
        delete(PastQuestion).where(
            PastQuestion.material_id == paper.material_id,
            PastQuestion.user_id == user_id,
            PastQuestion.source == "ai",
            PastQuestion.status == "draft",
        )
    )
    # Questions that stay (a student's own) keep their numbers: the new ones fit around them.
    ids: dict[str, uuid.UUID] = {
        number: question_id
        for number, question_id in await session.execute(
            select(PastQuestion.number, PastQuestion.id).where(
                PastQuestion.material_id == paper.material_id, PastQuestion.user_id == user_id
            )
        )
    }
    for question in built.questions:
        if question.number in ids:
            continue
        question_id = uuid.uuid4()
        ids[question.number] = question_id
        topics, kind = classified.get(question.number, ([], None))
        session.add(
            PastQuestion(
                id=question_id,
                user_id=user_id,
                module_id=paper.module_id,
                material_id=paper.material_id,
                parent_id=ids[question.parent] if question.parent is not None else None,
                number=question.number,
                marks=Decimal(str(question.marks)) if question.marks is not None else None,
                page=question.page,
                anchor=question.anchor,
                type=kind,
                position=question.position,
                source="ai",
                status="draft",
            )
        )
        await session.flush()
        session.add_all(
            PastQuestionTopic(
                question_id=question_id,
                topic_id=topic_id,
                user_id=user_id,
                module_id=paper.module_id,
                rank=rank,
            )
            for rank, topic_id in enumerate(topics, start=1)
        )
    paper.parse_status = "needs_review"
    paper.parse_error = None
    paper.parse_model = model[:MAX_MODEL]
    paper.ai_total = (
        Decimal(str(round(ai_total, 1))) if ai_total is not None and 0 < ai_total < 10000 else None
    )
    await session.execute(
        update(Job)
        .where(Job.id == ctx.job.id)
        .values(
            payload=dict(ctx.job.payload)
            | {"repeats": built.repeats, "unknown_codes": unknown_codes}
        )
    )
    await session.commit()


async def _paper(ctx: JobContext) -> PastPaper | None:
    return await ctx.session.scalar(
        select(PastPaper)
        .where(PastPaper.material_id == _material_id(ctx), PastPaper.user_id == ctx.job.user_id)
        .execution_options(populate_existing=True)
    )


async def run(ctx: JobContext) -> None:
    material_id, user_id = _material_id(ctx), ctx.job.user_id
    try:
        blocked = await parse_block(ctx.session, material_id, user_id=user_id)
    except NotFound:
        return  # deleted, or no longer a past paper
    if blocked is not None:
        raise JobError(blocked, retry=False)
    paper = await _paper(ctx)
    assert paper is not None
    module_id = paper.module_id
    paper.parse_status, paper.parse_error = "parsing", None
    spent = await job_calls(ctx.session, ctx.job.id, user_id=user_id)
    _, pages = await paper_pages_for_prompt(ctx.session, material_id, user_id=user_id)
    options, by_code = await _topic_options(ctx.session, module_id, user_id)
    await ctx.session.commit()
    settings = get_settings()
    budget = CallBudget(
        # A, C1, one call per page for B, and a few spare (repairs, fallbacks).
        limit=2 + len(pages) + SPARE_CALLS,
        job_id=ctx.job.id,
        used=spent.ran,
        max_repairs=SPARE_CALLS,
        turned_away=spent.turned_away,
        turned_away_limit=settings.topic_max_turned_away,
    )
    parse = Parse(ctx, budget)

    segmentation, seg_model = await parse.segment()
    built = build_questions(segmentation)
    if not built.questions:
        raise JobError(NOTHING, retry=False)
    classified, cls_model, unknown = await parse.classify(built, by_code, options)

    # Checked again before saving: nothing is saved for a paper that no longer qualifies.
    await parse.pages()
    blocked = await parse_block(ctx.session, material_id, user_id=user_id)
    if blocked is not None:
        raise JobError(blocked, retry=False)
    paper = await _paper(ctx)
    assert paper is not None
    await _save(
        ctx,
        paper,
        built,
        classified,
        model=f"{seg_model}; {cls_model or 'none'}",
        ai_total=segmentation.total_marks,
        unknown_codes=unknown,
    )


async def on_failure(ctx: JobContext, message: str, *, retrying: bool) -> None:
    """A parse that gave up is marked failed with words safe to show (an own script stays
    not parsed: it never is)."""
    if retrying:
        return
    await ctx.session.execute(
        update(PastPaper)
        .where(
            PastPaper.material_id == _material_id(ctx),
            PastPaper.user_id == ctx.job.user_id,
            PastPaper.own_submission.is_(False),
        )
        .values(parse_status="failed", parse_error=message[:1000])
    )
    await ctx.session.commit()
