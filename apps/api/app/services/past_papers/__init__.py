"""A past paper's details (ADR 0033): year, sitting, printed total, left-out pages, own script.

- Every material of kind ``past_paper`` has one ``past_papers`` row: made when it's uploaded
  or its kind changes to past paper, deleted (with its questions) when the kind changes away.
- ``own_submission`` turns ``allow_ai`` off in the same transaction and resets parsing; while
  it's on, AI can't be turned back on. Turning it off leaves AI off (the student turns it on).
- ``excluded_pages`` is stored sorted and without repeats, each page within the material's
  page count (any page from 1 while the count isn't known yet).
"""

import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.sources import OWN_SUBMISSION
from app.models import Material, PastPaper, PastQuestion
from app.schemas.past_papers import PaperDetails, PastPaperOut, PastPaperUpdate
from app.services.errors import Conflict, Invalid, NotFound

PAST_PAPER = "past_paper"
ONLY_FOR_PAST_PAPERS = "Year, sitting, printed total and own script are only for past papers."


async def add_paper(
    session: AsyncSession, material: Material, details: PaperDetails | None = None
) -> None:
    """Give a past paper its details row, in the caller's transaction (kept if it exists).

    An own script turns the material's AI off.
    """
    values = details.model_dump(exclude_none=True) if details is not None else {}
    if values.get("own_submission"):
        material.allow_ai = False
    await session.execute(
        insert(PastPaper)
        .values(
            material_id=material.id,
            user_id=material.user_id,
            module_id=material.module_id,
            **values,
        )
        .on_conflict_do_nothing(index_elements=["material_id"])
    )


async def drop_paper(session: AsyncSession, material: Material) -> None:
    """Remove a material's past-paper details and, by cascade, its questions."""
    await session.execute(
        delete(PastPaper).where(
            PastPaper.material_id == material.id, PastPaper.user_id == material.user_id
        )
    )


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


async def _out(session: AsyncSession, paper: PastPaper, *, user_id: uuid.UUID) -> PastPaperOut:
    count = await session.scalar(
        select(func.count())
        .select_from(PastQuestion)
        .where(PastQuestion.material_id == paper.material_id, PastQuestion.user_id == user_id)
    )
    return PastPaperOut(
        year=paper.year,
        sitting=paper.sitting,
        printed_total=float(paper.printed_total) if paper.printed_total is not None else None,
        excluded_pages=list(paper.excluded_pages),
        own_submission=paper.own_submission,
        parse_status=paper.parse_status,
        question_count=count or 0,
    )


async def get_paper(
    session: AsyncSession, material_id: uuid.UUID, *, user_id: uuid.UUID
) -> PastPaperOut:
    """``NotFound`` unless the material is the user's and a past paper."""
    paper, _ = await _paper(session, material_id, user_id=user_id)
    return await _out(session, paper, user_id=user_id)


def clean_pages(pages: list[int], page_count: int | None) -> list[int]:
    """Sorted, without repeats; ``Invalid`` for a page outside 1..page_count."""
    cleaned = sorted(set(pages))
    if any(page < 1 for page in cleaned):
        raise Invalid("Page numbers start at 1.")
    if page_count is not None and any(page > page_count for page in cleaned):
        raise Invalid(f"This paper has {page_count} pages: leave out pages 1 to {page_count}.")
    return cleaned


async def update_paper(
    session: AsyncSession, material_id: uuid.UUID, data: PastPaperUpdate, *, user_id: uuid.UUID
) -> PastPaperOut:
    paper, material = await _paper(session, material_id, user_id=user_id)
    changes = data.model_dump(exclude_unset=True)
    if "excluded_pages" in changes:
        changes["excluded_pages"] = clean_pages(changes["excluded_pages"], material.page_count)
    if changes.get("own_submission"):
        material.allow_ai = False
        changes["parse_status"] = "not_parsed"
    for field, value in changes.items():
        setattr(paper, field, value)
    await session.commit()
    paper, _ = await _paper(session, material_id, user_id=user_id)
    return await _out(session, paper, user_id=user_id)


OWN_SCRIPT_KIND = "This is marked as your own script. Untick that in Paper details first."


def check_kind_change(material: Material) -> None:
    """``Conflict`` when a past paper marked as the student's own script would change kind:
    its details (and with them the protection) would go (ADR 0034)."""
    if material.paper is not None and material.paper.own_submission:
        raise Conflict(OWN_SCRIPT_KIND)


def check_allow_ai(material: Material, allow_ai: bool | None) -> None:
    """``Invalid`` when turning AI on for the student's own script."""
    if allow_ai and material.paper is not None and material.paper.own_submission:
        raise Invalid(OWN_SUBMISSION)
