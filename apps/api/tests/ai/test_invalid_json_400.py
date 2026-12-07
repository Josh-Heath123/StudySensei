"""Groq's JSON mode can answer HTTP 400 "Failed to generate JSON" (code json_validate_failed)
when the model couldn't produce valid JSON. That's this model's failure on this request, not a
bad request: the next model takes it, like a 413, with no cooldown (ADR 0036). Any other 400
still fails at once (decision 0007)."""

import httpx
import pytest
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.adapter import OpenAICompatAdapter, ProviderError
from app.ai.client import CallBudget
from app.ai.errors import AIInvalidOutput, AIRequestFailed
from app.ai.messages import system, user
from app.ai.routes import providers
from app.core.config import Settings
from app.models import User
from tests.ai.conftest import MakeClient, routes
from tests.ai.test_client import outcomes
from tests.fakes import FakeLLM, ok

MESSAGES = [system("You list topics."), user("Some invented course text.")]
GROQ_FIRST = routes("groq/oss-120b", "gemini/flash")


class Topics(BaseModel):
    topics: list[str]


def failed_json(
    message: str = "Failed to generate JSON. Please adjust your prompt.",
) -> httpx.Response:
    return httpx.Response(
        400,
        json={
            "error": {
                "message": message,
                "type": "invalid_request_error",
                "code": "json_validate_failed",
            }
        },
    )


def failed_json_message_only() -> httpx.Response:
    return httpx.Response(400, json={"error": {"message": "Failed to validate JSON."}})


@pytest.mark.parametrize(
    ("response", "invalid"),
    [
        (failed_json(), True),
        (failed_json("Something else went wrong"), True),  # the code alone is enough
        (failed_json_message_only(), True),
        (httpx.Response(400, json={"error": {"message": "Failed to generate JSON"}}), True),
        (httpx.Response(400, json={"error": {"message": "Invalid argument."}}), False),
        (httpx.Response(400, text="not json at all"), False),
    ],
)
async def test_the_adapter_marks_a_json_400_as_invalid_output(
    settings: Settings, response: httpx.Response, invalid: bool
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return response

    provider = providers(settings)["groq"]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        adapter = OpenAICompatAdapter(provider, http)
        with pytest.raises(ProviderError) as caught:
            await adapter.complete("oss-120b", MESSAGES, json_mode=True)
    assert caught.value.invalid_output is invalid
    assert caught.value.status == 400
    assert not caught.value.turned_away


async def test_a_json_400_moves_on_to_the_next_model(
    make_client: MakeClient, fake_llm: FakeLLM, session: AsyncSession, user_a: User
) -> None:
    fake_llm.reply("oss-120b", failed_json())
    fake_llm.reply("flash", ok('{"topics": ["REST"]}'))

    result = await make_client(ai_smart=GROQ_FIRST).complete_json(
        "smart", MESSAGES, Topics, purpose="topics", user_id=user_a.id
    )

    assert result.topics == ["REST"]
    assert await outcomes(session, user_a.id) == [
        ("gemini/flash", "ok"),
        ("groq/oss-120b", "invalid_json"),
    ]


async def test_a_json_400_by_message_alone_moves_on_too(
    make_client: MakeClient, fake_llm: FakeLLM, user_a: User
) -> None:
    fake_llm.reply("oss-120b", failed_json_message_only())
    fake_llm.reply("flash", ok('{"topics": ["gRPC"]}'))

    result = await make_client(ai_smart=GROQ_FIRST).complete_json(
        "smart", MESSAGES, Topics, purpose="topics", user_id=user_a.id
    )

    assert result.topics == ["gRPC"]


async def test_a_json_400_leaves_no_cooldown(
    make_client: MakeClient, fake_llm: FakeLLM, user_a: User
) -> None:
    fake_llm.reply("oss-120b", failed_json(), ok('{"topics": ["Later"]}'))
    fake_llm.reply("flash", ok('{"topics": ["Now"]}'))
    client = make_client(ai_smart=GROQ_FIRST)

    first = await client.complete_json("smart", MESSAGES, Topics, purpose="t", user_id=user_a.id)
    second = await client.complete_json("smart", MESSAGES, Topics, purpose="t", user_id=user_a.id)

    assert (first.topics, second.topics) == (["Now"], ["Later"])  # Groq is asked again


async def test_a_json_400_counts_as_a_call_that_ran(
    make_client: MakeClient, fake_llm: FakeLLM, user_a: User
) -> None:
    fake_llm.reply("oss-120b", failed_json())
    fake_llm.reply("flash", ok('{"topics": ["REST"]}'))
    budget = CallBudget(limit=5)

    await make_client(ai_smart=GROQ_FIRST).complete_json(
        "smart", MESSAGES, Topics, purpose="topics", user_id=user_a.id, budget=budget
    )

    assert (budget.used, budget.turned_away) == (2, 0)


async def test_every_model_failing_json_raises_invalid_output(
    make_client: MakeClient, fake_llm: FakeLLM, user_a: User
) -> None:
    fake_llm.reply("oss-120b", failed_json())
    fake_llm.reply("flash", failed_json_message_only())

    with pytest.raises(AIInvalidOutput):
        await make_client(ai_smart=GROQ_FIRST).complete_json(
            "smart", MESSAGES, Topics, purpose="topics", user_id=user_a.id
        )


async def test_any_other_400_still_fails_at_once(
    make_client: MakeClient, fake_llm: FakeLLM, user_a: User
) -> None:
    fake_llm.reply("oss-120b", httpx.Response(400, json={"error": {"message": "Bad model."}}))
    fake_llm.reply("flash", ok('{"topics": ["never"]}'))

    with pytest.raises(AIRequestFailed):
        await make_client(ai_smart=GROQ_FIRST).complete_json(
            "smart", MESSAGES, Topics, purpose="topics", user_id=user_a.id
        )
    assert len(fake_llm.requests) == 1
