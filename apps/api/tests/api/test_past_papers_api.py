"""Past-paper details over HTTP (ADR 0033): upload with year and sitting, the paper endpoint,
kind changes, own scripts and left-out pages."""

import uuid
from typing import Any

from httpx import AsyncClient
from sqlalchemy import event, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Material, PastPaper, PastQuestion
from tests.academics.conftest import Rows
from tests.api.test_materials_api import upload
from tests.materials import samples


def fields(field: str, value: object) -> dict[str, Any]:
    return {field: value}


OWN = "This is your own submission. It's never sent to AI."


async def upload_paper(api: AsyncClient, rows: Rows, name: str = "ST1.pdf", **form: Any) -> Any:
    response = await upload(
        api, rows.module.id, name, samples.pdf(3) + name.encode(), kind="past_paper", **form
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_a_past_paper_upload_takes_year_sitting_and_total(
    alice_api: AsyncClient, alice: Rows
) -> None:
    body = await upload_paper(alice_api, alice, year=2017, sitting="test_1", printed_total="50")

    assert body["paper"] == {
        "year": 2017,
        "sitting": "test_1",
        "own_submission": False,
        "excluded_page_count": 0,
    }
    paper = (await alice_api.get(f"/materials/{body['id']}/paper")).json()
    assert paper == {
        "year": 2017,
        "sitting": "test_1",
        "printed_total": 50.0,
        "excluded_pages": [],
        "own_submission": False,
        "parse_status": "not_parsed",
        "question_count": 0,
    }


async def test_a_past_paper_without_details_still_gets_its_row(
    alice_api: AsyncClient, alice: Rows
) -> None:
    body = await upload_paper(alice_api, alice)
    assert body["paper"]["year"] is None
    assert (await alice_api.get(f"/materials/{body['id']}/paper")).status_code == 200


async def test_an_own_script_upload_turns_ai_off(alice_api: AsyncClient, alice: Rows) -> None:
    body = await upload_paper(alice_api, alice, own_submission=True, allow_ai=True)
    assert (body["allow_ai"], body["paper"]["own_submission"]) == (False, True)


async def test_paper_fields_on_another_kind_are_422(
    alice_api: AsyncClient, alice: Rows, session: AsyncSession
) -> None:
    for field, value in [
        ("year", 2017),
        ("sitting", "exam"),
        ("printed_total", "50"),
        ("own_submission", False),
    ]:
        response = await upload(alice_api, alice.module.id, kind="slides", **fields(field, value))
        assert response.status_code == 422, field
    assert await session.scalar(select(func.count()).select_from(Material)) == 0


async def test_bad_paper_fields_are_422(alice_api: AsyncClient, alice: Rows) -> None:
    for field, value in [
        ("year", 1989),
        ("year", 2101),
        ("sitting", "midterm"),
        ("printed_total", "0"),
        ("printed_total", "12.25"),
    ]:
        response = await upload(
            alice_api, alice.module.id, kind="past_paper", **fields(field, value)
        )
        assert response.status_code == 422, (field, value)


async def test_the_paper_endpoint_is_404_for_other_kinds(
    alice_api: AsyncClient, alice: Rows
) -> None:
    slides = (await upload(alice_api, alice.module.id)).json()
    assert slides["paper"] is None
    assert (await alice_api.get(f"/materials/{slides['id']}/paper")).status_code == 404
    patched = await alice_api.patch(f"/materials/{slides['id']}/paper", json={"year": 2017})
    assert patched.status_code == 404
    assert (await alice_api.get(f"/materials/{uuid.uuid4()}/paper")).status_code == 404


async def test_changing_the_kind_adds_and_removes_the_paper_and_its_questions(
    alice_api: AsyncClient, alice: Rows, session: AsyncSession
) -> None:
    slides = (await upload(alice_api, alice.module.id)).json()
    to_paper = await alice_api.patch(f"/materials/{slides['id']}", json={"kind": "past_paper"})
    assert to_paper.json()["paper"]["year"] is None
    await alice_api.patch(f"/materials/{slides['id']}/paper", json={"year": 2018})
    material_id = uuid.UUID(slides["id"])
    session.add(
        PastQuestion(
            user_id=alice.user.id,
            module_id=alice.module.id,
            material_id=material_id,
            number="1",
            page=1,
            position=0,
            source="ai",
        )
    )
    await session.commit()
    assert (await alice_api.get(f"/materials/{material_id}/paper")).json()["question_count"] == 1

    back = await alice_api.patch(f"/materials/{material_id}", json={"kind": "notes"})

    assert back.json()["paper"] is None
    assert await session.get(PastPaper, material_id) is None
    left = await session.scalar(
        select(func.count())
        .select_from(PastQuestion)
        .where(PastQuestion.material_id == material_id)
    )
    assert left == 0
    # Back to a past paper: a fresh row, the old details gone.
    again = await alice_api.patch(f"/materials/{material_id}", json={"kind": "past_paper"})
    assert again.json()["paper"]["year"] is None


async def test_an_own_script_turns_ai_off_and_keeps_it_off(
    alice_api: AsyncClient, alice: Rows, session: AsyncSession
) -> None:
    body = await upload_paper(alice_api, alice)
    material_id = body["id"]
    assert body["allow_ai"] is True
    await session.execute(
        update(PastPaper)
        .where(PastPaper.material_id == uuid.UUID(material_id))
        .values(parse_status="needs_review")
    )
    await session.commit()

    marked = await alice_api.patch(f"/materials/{material_id}/paper", json={"own_submission": True})
    assert marked.status_code == 200
    assert (marked.json()["own_submission"], marked.json()["parse_status"]) == (True, "not_parsed")
    material = (await alice_api.get(f"/materials/{material_id}")).json()
    assert material["allow_ai"] is False

    refused = await alice_api.patch(f"/materials/{material_id}", json={"allow_ai": True})
    assert refused.status_code == 422
    assert OWN in refused.text
    assert (await alice_api.get(f"/materials/{material_id}")).json()["allow_ai"] is False

    # Unmarked, AI stays off until the student turns it on.
    await alice_api.patch(f"/materials/{material_id}/paper", json={"own_submission": False})
    assert (await alice_api.get(f"/materials/{material_id}")).json()["allow_ai"] is False
    turned_on = await alice_api.patch(f"/materials/{material_id}", json={"allow_ai": True})
    assert turned_on.json()["allow_ai"] is True


async def test_left_out_pages_are_sorted_unique_and_within_the_page_count(
    alice_api: AsyncClient, alice: Rows, session: AsyncSession
) -> None:
    body = await upload_paper(alice_api, alice)
    path = f"/materials/{body['id']}/paper"
    # The page count isn't known until extraction: any page from 1 is accepted.
    early = await alice_api.patch(path, json={"excluded_pages": [9, 2, 2]})
    assert early.json()["excluded_pages"] == [2, 9]
    assert (await alice_api.patch(path, json={"excluded_pages": [0]})).status_code == 422

    await session.execute(
        update(Material).where(Material.id == uuid.UUID(body["id"])).values(page_count=3)
    )
    await session.commit()
    too_far = await alice_api.patch(path, json={"excluded_pages": [1, 4]})
    assert too_far.status_code == 422
    assert "3 pages" in too_far.text
    kept = await alice_api.patch(path, json={"excluded_pages": [3, 1, 3]})
    assert kept.json()["excluded_pages"] == [1, 3]
    listed = (await alice_api.get(f"/modules/{alice.module.id}/materials")).json()
    assert listed[0]["paper"]["excluded_page_count"] == 2


async def test_paper_patch_nulls_and_bad_values(alice_api: AsyncClient, alice: Rows) -> None:
    body = await upload_paper(alice_api, alice, year=2017, sitting="exam", printed_total="75.5")
    path = f"/materials/{body['id']}/paper"
    cleared = await alice_api.patch(
        path, json={"year": None, "sitting": None, "printed_total": None}
    )
    assert cleared.status_code == 200
    assert (cleared.json()["year"], cleared.json()["printed_total"]) == (None, None)
    for payload in [
        {"excluded_pages": None},
        {"own_submission": None},
        {"year": 3000},
        {"sitting": "midterm"},
        {"parse_status": "confirmed"},
    ]:
        assert (await alice_api.patch(path, json=payload)).status_code == 422, payload


async def test_the_list_loads_papers_without_a_query_each(
    alice_api: AsyncClient, alice: Rows, session: AsyncSession
) -> None:
    async def queries_for_list() -> int:
        count = 0

        def counted(*_: object) -> None:
            nonlocal count
            count += 1

        engine = session.bind.sync_engine  # type: ignore[union-attr]
        event.listen(engine, "before_cursor_execute", counted)
        try:
            response = await alice_api.get(f"/modules/{alice.module.id}/materials")
        finally:
            event.remove(engine, "before_cursor_execute", counted)
        assert response.status_code == 200
        return count

    await upload_paper(alice_api, alice, "one.pdf")
    one = await queries_for_list()
    for n in range(4):
        await upload_paper(alice_api, alice, f"more{n}.pdf", year=2010 + n)
    five = await queries_for_list()

    listed = (await alice_api.get(f"/modules/{alice.module.id}/materials")).json()
    assert len(listed) == 5
    assert sorted(m["paper"]["year"] or 0 for m in listed) == [0, 2010, 2011, 2012, 2013]
    assert five == one


# --- an own script keeps its protection through a kind change (ADR 0034) ----------------

OWN_KIND = "This is marked as your own script. Untick that in Paper details first."


async def test_an_own_script_cannot_change_kind_until_unticked(
    alice_api: AsyncClient, alice: Rows, session: AsyncSession
) -> None:
    body = await upload_paper(alice_api, alice, own_submission="true")
    material_id = body["id"]

    refused = await alice_api.patch(f"/materials/{material_id}", json={"kind": "notes"})

    assert refused.status_code == 409
    assert OWN_KIND in refused.text
    material = (await alice_api.get(f"/materials/{material_id}")).json()
    assert (material["kind"], material["allow_ai"]) == ("past_paper", False)
    assert material["paper"]["own_submission"] is True
    row = await session.scalar(
        select(PastPaper)
        .where(PastPaper.material_id == uuid.UUID(material_id))
        .execution_options(populate_existing=True)
    )
    assert row is not None and row.own_submission is True

    await alice_api.patch(f"/materials/{material_id}/paper", json={"own_submission": False})
    changed = await alice_api.patch(f"/materials/{material_id}", json={"kind": "notes"})
    assert changed.status_code == 200
    assert (changed.json()["kind"], changed.json()["paper"]) == ("notes", None)
