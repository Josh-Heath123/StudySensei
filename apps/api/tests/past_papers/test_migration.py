"""Migration 0029 (past papers) goes down and up, and backfills a row per past_paper material."""

import asyncio
from pathlib import Path

import asyncpg
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

from app.core.config import get_settings

CONFIG = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
TABLES = ("past_papers", "past_questions", "past_question_topics")


async def _connect() -> asyncpg.Connection:
    url = make_url(get_settings().database_url)
    return await asyncpg.connect(
        user=url.username,
        password=url.password,
        host=url.host,
        port=url.port,
        database=url.database,
    )


async def _tables() -> set[str]:
    connection = await _connect()
    try:
        rows = await connection.fetch(
            "SELECT table_name FROM information_schema.tables WHERE table_name = ANY($1::text[])",
            list(TABLES),
        )
        return {row["table_name"] for row in rows}
    finally:
        await connection.close()


async def _seed_materials() -> None:
    """A user and module with two past papers, slides and a test (at 0028, no past_papers)."""
    connection = await _connect()
    try:
        user = await connection.fetchval(
            "INSERT INTO users (id, email, display_name) "
            "VALUES (gen_random_uuid(), 'm0029@example.test', 'M') RETURNING id"
        )
        module = await connection.fetchval(
            "INSERT INTO modules (id, user_id, code, name, colour) "
            "VALUES (gen_random_uuid(), $1, 'MIG029', 'M', '#336699') RETURNING id",
            user,
        )
        for n, kind in enumerate(["past_paper", "past_paper", "slides", "test"]):
            await connection.execute(
                "INSERT INTO materials (id, user_id, module_id, kind, title, original_filename, "
                "content_type, size_bytes, sha256) VALUES (gen_random_uuid(), $1, $2, $3, 'M', "
                "'m.pdf', 'application/pdf', 1, $4)",
                user,
                module,
                kind,
                f"{n:064x}",
            )
    finally:
        await connection.close()


async def _backfilled() -> tuple[int, int, list[tuple[object, ...]]]:
    connection = await _connect()
    try:
        papers = await connection.fetchval(
            "SELECT count(*) FROM materials m JOIN modules o ON o.id = m.module_id "
            "WHERE o.code = 'MIG029' AND m.kind = 'past_paper'"
        )
        rows = await connection.fetch(
            "SELECT p.year, p.sitting, p.printed_total, p.excluded_pages, p.own_submission, "
            "p.parse_status, m.kind, p.user_id = m.user_id AND p.module_id = m.module_id AS same "
            "FROM past_papers p JOIN materials m ON m.id = p.material_id "
            "JOIN modules o ON o.id = p.module_id WHERE o.code = 'MIG029'"
        )
        return papers, len(rows), [tuple(row) for row in rows]
    finally:
        await connection.close()


async def _forget_seed() -> None:
    connection = await _connect()
    try:
        await connection.execute("DELETE FROM users WHERE email = 'm0029@example.test'")
    finally:
        await connection.close()


def test_0029_goes_down_and_up_and_backfills_past_papers(migrated_db: None) -> None:
    command.downgrade(CONFIG, "0028")
    try:
        assert asyncio.run(_tables()) == set()
        asyncio.run(_seed_materials())
    finally:
        command.upgrade(CONFIG, "head")
    try:
        assert asyncio.run(_tables()) == set(TABLES)
        papers, rows, values = asyncio.run(_backfilled())
        assert (papers, rows) == (2, 2)
        assert values == [(None, None, None, [], False, "not_parsed", "past_paper", True)] * 2
    finally:
        asyncio.run(_forget_seed())


async def _transcription_schema() -> tuple[bool, bool]:
    connection = await _connect()
    try:
        table = await connection.fetchval(
            "SELECT count(*) FROM information_schema.tables "
            "WHERE table_name = 'page_transcriptions'"
        )
        index = await connection.fetchval(
            "SELECT count(*) FROM pg_indexes WHERE indexname = 'uq_jobs_one_pending_transcription'"
        )
        return bool(table), bool(index)
    finally:
        await connection.close()


def test_0030_goes_down_and_up(migrated_db: None) -> None:
    command.downgrade(CONFIG, "0029")
    try:
        assert asyncio.run(_transcription_schema()) == (False, False)
    finally:
        command.upgrade(CONFIG, "head")
    assert asyncio.run(_transcription_schema()) == (True, True)


async def _parsing_schema() -> tuple[set[str], bool]:
    connection = await _connect()
    try:
        columns = await connection.fetch(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'past_papers' "
            "AND column_name IN ('parse_error', 'parse_model', 'ai_total')"
        )
        index = await connection.fetchval(
            "SELECT count(*) FROM pg_indexes WHERE indexname = 'uq_jobs_one_pending_parse'"
        )
        return {row["column_name"] for row in columns}, bool(index)
    finally:
        await connection.close()


def test_0031_goes_down_and_up(migrated_db: None) -> None:
    command.downgrade(CONFIG, "0030")
    try:
        assert asyncio.run(_parsing_schema()) == (set(), False)
    finally:
        command.upgrade(CONFIG, "head")
    assert asyncio.run(_parsing_schema()) == ({"parse_error", "parse_model", "ai_total"}, True)
