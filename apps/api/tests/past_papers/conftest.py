import hashlib
import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Material, MaterialPage, Module, PastPaper, PastQuestion, User
from tests.academics.conftest import Rows, make_rows


@pytest.fixture
async def alice(session: AsyncSession, user_a: User) -> Rows:
    return await make_rows(session, user_a)


@pytest.fixture
async def bob(session: AsyncSession, user_b: User) -> Rows:
    return await make_rows(session, user_b)


async def add_paper(
    session: AsyncSession,
    user: User,
    module: Module,
    title: str = "Paper",
    *,
    pages: int = 3,
    texts: list[str] | None = None,
) -> Material:
    """A past paper with its extracted pages and its past_papers row (bypassing the services)."""
    material = Material(
        user_id=user.id,
        module_id=module.id,
        kind="past_paper",
        title=title,
        original_filename=f"{title}.pdf",
        content_type="application/pdf",
        size_bytes=10,
        sha256=hashlib.sha256(f"{title}{uuid.uuid4()}".encode()).hexdigest(),
        status="ready",
        page_count=pages,
    )
    session.add(material)
    await session.flush()
    texts = texts or [f"Question page {n}" for n in range(1, pages + 1)]
    session.add_all(
        MaterialPage(
            user_id=user.id,
            material_id=material.id,
            page_number=n,
            title=None,
            text=text,
            char_count=len(text),
            is_scanned=False,
        )
        for n, text in enumerate(texts, start=1)
    )
    session.add(PastPaper(material_id=material.id, user_id=user.id, module_id=module.id))
    await session.commit()
    return material


def question(paper: Material, number: str = "1", **values: object) -> PastQuestion:
    fields: dict[str, object] = {
        "user_id": paper.user_id,
        "module_id": paper.module_id,
        "material_id": paper.id,
        "number": number,
        "page": 1,
        "position": 0,
        "source": "ai",
    }
    return PastQuestion(**(fields | values))
