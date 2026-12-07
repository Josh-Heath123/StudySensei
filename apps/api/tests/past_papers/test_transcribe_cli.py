"""The transcription CLI prints counts, flags and page numbers only: never titles or text."""

import io

from sqlalchemy.ext.asyncio import AsyncSession

from app.past_papers.transcribe import dry_run, list_papers
from tests.academics.conftest import Rows
from tests.past_papers.conftest import add_paper, reviewed

LONG = "Question 1 explains the protocol in full. " * 8


async def test_list_and_dry_run_print_no_titles(session: AsyncSession, alice: Rows) -> None:
    paper = await add_paper(
        session,
        alice.user,
        alice.module,
        "SECRET TITLE",
        texts=[LONG, "", ""],
        scanned=frozenset({2, 3}),
    )
    paper_id, user_id = paper.id, alice.user.id
    await reviewed(session, paper, excluded_pages=[3])

    listed, planned = io.StringIO(), io.StringIO()
    await list_papers(session, user_id, listed)
    await dry_run(session, paper_id, user_id, planned)

    rows = listed.getvalue().splitlines()
    assert rows[1].split("\t") == [str(paper_id), "2017", "test_1", "False", "True", "3", "2", "1"]
    assert planned.getvalue() == "Would send 1 pages: 2\n"
    assert "SECRET" not in listed.getvalue() + planned.getvalue()
