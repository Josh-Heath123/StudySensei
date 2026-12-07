import hashlib
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.client import LLMClient, set_llm_client
from app.models import (
    Material,
    MaterialPage,
    Module,
    PageTranscription,
    PastPaper,
    PastQuestion,
    User,
)
from tests.academics.conftest import Rows, make_rows
from tests.ai.conftest import (  # noqa: F401 (fixtures shared with the AI client tests)
    MakeClient,
    fake_llm,
    make_client,
    settings,
    sleeps,
    usage_sessions,
)


@pytest.fixture
def client(make_client: MakeClient) -> Iterator[LLMClient]:  # noqa: F811
    """The process's LLM client, on the fake transport (jobs call get_llm_client())."""
    llm = make_client()
    set_llm_client(llm)
    yield llm
    set_llm_client(None)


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
    scanned: frozenset[int] = frozenset(),
    content_type: str = "application/pdf",
    sha256: str | None = None,
) -> Material:
    """A past paper with its extracted pages and its past_papers row (bypassing the services).

    Pages in ``scanned`` have no text layer."""
    material = Material(
        user_id=user.id,
        module_id=module.id,
        kind="past_paper",
        title=title,
        original_filename=f"{title}.pdf",
        content_type=content_type,
        size_bytes=10,
        sha256=sha256 or hashlib.sha256(f"{title}{uuid.uuid4()}".encode()).hexdigest(),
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
            text="" if n in scanned else text,
            char_count=0 if n in scanned else len(text),
            is_scanned=n in scanned,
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


async def set_paper(session: AsyncSession, paper: Material, **values: object) -> None:
    await session.execute(
        update(PastPaper).where(PastPaper.material_id == paper.id).values(**values)
    )
    await session.commit()


async def reviewed(session: AsyncSession, paper: Material, **values: object) -> None:
    """Year and sitting set: the student has reviewed the paper's details."""
    await set_paper(session, paper, **({"year": 2017, "sitting": "test_1"} | values))


async def add_transcription(session: AsyncSession, paper: Material, page: int, text: str) -> None:
    session.add(
        PageTranscription(
            material_id=paper.id,
            page_number=page,
            user_id=paper.user_id,
            module_id=paper.module_id,
            text=text,
            model="fake/model",
            prompt_version=2,
        )
    )
    await session.commit()
