from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import groq
import httpx
import pytest

from econsight.api.schemas import RAGResponse
from econsight.rag import query_engine as qe


@pytest.fixture(autouse=True)
def _empty_cache() -> Iterator[None]:
    qe._cache.clear()
    yield
    qe._cache.clear()


def _reply(text: str) -> MagicMock:
    reply = MagicMock()
    reply.choices[0].message.content = text
    return reply


def _rate_limited() -> groq.RateLimitError:
    request = httpx.Request("POST", "https://api.groq.com")
    return groq.RateLimitError("limit", response=httpx.Response(429, request=request), body=None)


async def test_backup_model_answers_when_the_main_one_is_rate_limited() -> None:
    client = MagicMock()
    client.chat.completions.create = AsyncMock(side_effect=[_rate_limited(), _reply("hello")])
    with patch.object(qe, "_client", client):
        assert await qe._complete("s", "u", ("a", "b")) == "hello"
    models = [c.kwargs["model"] for c in client.chat.completions.create.await_args_list]
    assert models == ["a", "b"]


async def test_unavailable_only_when_every_model_fails() -> None:
    client = MagicMock()
    client.chat.completions.create = AsyncMock(side_effect=[_rate_limited(), _rate_limited()])
    with patch.object(qe, "_client", client), pytest.raises(qe.RAGUnavailableError):
        await qe._complete("s", "u", ("a", "b"))


async def test_small_model_never_writes_explanations() -> None:
    complete = AsyncMock(return_value="ok")
    chunks = AsyncMock(return_value=[{"title": "t", "text": "x"}])
    with (
        patch.object(qe, "_complete", complete),
        patch.object(qe, "retrieve", chunks),
        patch.object(qe, "db_connection_readonly", side_effect=RuntimeError),
    ):
        await qe._narrative_answer("Why?")
    assert complete.await_args is not None
    assert complete.await_args.args[2] == (qe._LARGE,)


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What is the current inflation trend in Canada?", "narrative"),
        ("How has the overnight rate affected the yield spread?", "narrative"),
        ("What does the economic health score indicate?", "narrative"),
        ("How accurate are the forecasts?", "narrative"),
        ("Is unemployment higher or lower than a year ago?", "narrative"),
        ("Is inflation falling?", "narrative"),
        ("What was the CPI in January 2024?", "sql"),
        ("What is the latest unemployment rate?", "sql"),
        ("When was the overnight rate highest?", "sql"),
        ("What was the reason for the drop in 2022?", None),
        ("How did inflation change in 2022?", None),
        ("How much did GDP grow?", None),
        ("Is the economy healthy?", None),
    ],
)
def test_only_obvious_questions_skip_the_model(question: str, expected: str | None) -> None:
    assert qe._route(question) == expected


async def test_repeated_question_is_answered_once_until_the_data_changes() -> None:
    handler = AsyncMock(return_value=RAGResponse(answer="6.4", sources=[], query_type="sql"))
    versions = AsyncMock(side_effect=["v1", "v1", "v2"])
    with patch.object(qe, "_sql_answer", handler), patch.object(qe, "_data_version", versions):
        await qe.answer("What is the latest unemployment rate?")
        await qe.answer("  what is the latest  unemployment rate ")
        assert handler.await_count == 1
        await qe.answer("What is the latest unemployment rate?")
        assert handler.await_count == 2


@pytest.mark.parametrize("version", ["v1", None])
async def test_errors_and_unversioned_answers_are_not_reused(version: str | None) -> None:
    kind = qe._UnsavedResponse if version else RAGResponse
    handler = AsyncMock(return_value=kind(answer="x", sources=[], query_type="sql"))
    with (
        patch.object(qe, "_sql_answer", handler),
        patch.object(qe, "_data_version", AsyncMock(return_value=version)),
    ):
        await qe.answer("What is the latest unemployment rate?")
        await qe.answer("What is the latest unemployment rate?")
    assert handler.await_count == 2
