from unittest.mock import AsyncMock, MagicMock, patch

import groq
import httpx
from httpx import ASGITransport, AsyncClient


async def test_rag_query_returns_response_shape():
    from econsight.api.main import app

    mock_resp = MagicMock()
    mock_resp.answer = "CPI was 136.0 in January 2024."
    mock_resp.sources = ["database"]
    mock_resp.query_type = "sql"

    with patch("econsight.api.routers.rag.answer", new_callable=AsyncMock, return_value=mock_resp):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            r = await client.post("/api/rag/query", json={"question": "what was CPI in Jan 2024?"})

    assert r.status_code == 200
    body = r.json()
    assert "answer" in body
    assert "sources" in body
    assert body["query_type"] in ("sql", "narrative")


async def test_rag_sql_allowlist_rejects_dangerous():
    from econsight.rag.query_engine import _is_safe_sql
    assert _is_safe_sql("SELECT * FROM marts.mart_monthly_macro_indicators") is True
    assert _is_safe_sql("DROP TABLE marts.model_forecasts") is False
    assert _is_safe_sql("SELECT 1; DELETE FROM raw.statcan_observations") is False
    assert _is_safe_sql("delete from raw.boc_observations") is False


async def test_rag_narrative_response_has_sources():
    from econsight.api.main import app

    mock_resp = MagicMock()
    mock_resp.answer = "The yield spread widened due to rate cuts."
    mock_resp.sources = ["3. VAR/VECM Results", "7. Economic Health Score"]
    mock_resp.query_type = "narrative"

    with patch("econsight.api.routers.rag.answer", new_callable=AsyncMock, return_value=mock_resp):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            r = await client.post(
                "/api/rag/query",
                json={"question": "why is yield spread widening?"},
            )

    assert r.status_code == 200
    body = r.json()
    assert body["query_type"] == "narrative"
    assert len(body["sources"]) > 0


def _completion(content: str) -> MagicMock:
    resp = MagicMock()
    resp.choices[0].message.content = content
    return resp


def _groq(*contents: str) -> MagicMock:
    client = MagicMock()
    client.chat.completions.create = AsyncMock(side_effect=[_completion(c) for c in contents])
    return client


def _readonly_db(rows: list[tuple[object, ...]], cols: list[str]) -> tuple[MagicMock, AsyncMock]:
    cur = AsyncMock()
    cur.fetchmany.return_value = rows
    cur.description = [(c,) for c in cols]
    conn = MagicMock()
    conn.cursor.return_value.__aenter__ = AsyncMock(return_value=cur)
    conn.cursor.return_value.__aexit__ = AsyncMock(return_value=False)
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=conn)
    factory.return_value.__aexit__ = AsyncMock(return_value=False)
    return factory, cur


async def _post(question: str = "What is the latest unemployment rate?"):
    from econsight.api.main import app

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.post("/api/rag/query", json={"question": question})


async def test_sql_with_trailing_semicolon_is_executed():
    db, cur = _readonly_db([(6.6,)], ["unemployment_rate"])
    query = "SELECT unemployment_rate FROM marts.mart_monthly_macro_indicators LIMIT 1"
    with (
        patch("econsight.rag.query_engine._client", _groq(f"```sql\n{query};\n```")),
        patch("econsight.rag.query_engine.db_connection_readonly", db),
    ):
        r = await _post()

    assert r.status_code == 200
    assert "6.6" in r.json()["answer"]
    cur.execute.assert_awaited_once_with(query)


async def test_stacked_statements_are_still_rejected():
    db, cur = _readonly_db([], [])
    with (
        patch("econsight.rag.query_engine._client", _groq("SELECT 1; SELECT 2;")),
        patch("econsight.rag.query_engine.db_connection_readonly", db),
    ):
        r = await _post()

    assert "read-only" in r.json()["answer"]
    cur.execute.assert_not_awaited()


async def test_every_groq_call_leaves_room_for_reasoning():
    db, _ = _readonly_db([(6.6,)], ["unemployment_rate"])
    client = _groq("sql", "SELECT 1")
    with (
        patch("econsight.rag.query_engine._client", client),
        patch("econsight.rag.query_engine.db_connection_readonly", db),
    ):
        await _post("Unemployment rate now?")

    calls = client.chat.completions.create.await_args_list
    assert len(calls) == 2
    for call in calls:
        assert call.kwargs["reasoning_effort"] == "low"
        assert call.kwargs["max_completion_tokens"] >= 1024


async def test_groq_failure_returns_503_without_leaking_details():
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    error = groq.AuthenticationError(
        "Invalid API Key", response=httpx.Response(401, request=request), body=None
    )
    client = MagicMock()
    client.chat.completions.create = AsyncMock(side_effect=error)
    with patch("econsight.rag.query_engine._client", client):
        r = await _post()

    assert r.status_code == 503
    assert "unavailable" in r.json()["detail"]
    assert "API Key" not in r.json()["detail"]


async def test_empty_model_reply_returns_503():
    with patch("econsight.rag.query_engine._client", _groq("", "")):
        r = await _post()

    assert r.status_code == 503
