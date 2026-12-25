from __future__ import annotations

import re

from groq import AsyncGroq, GroqError

from econsight.api.schemas import RAGResponse
from econsight.config import get_logger, settings
from econsight.db.connection import db_connection_readonly
from econsight.rag.retriever import retrieve
from econsight.rag.snapshot import live_snapshot

logger = get_logger(__name__)

_client = AsyncGroq(api_key=settings.groq_api_key)
_MODEL = "openai/gpt-oss-120b"
# Reasoning tokens count toward this limit, so a tight cap yields an empty reply.
_MAX_COMPLETION_TOKENS = 2048

_SCHEMA_CONTEXT = """
Available tables (SELECT only, marts schema):
- marts.mart_monthly_macro_indicators: period_date, gdp, cpi, unemployment_rate, ippi,
  retail_trade, overnight_rate, cadusd, bond_10yr, m2pp, cpi_yoy, yield_spread,
  unemployment_delta, data_complete
- marts.model_forecasts: period_date, target, horizon_months, model_type, point_forecast,
  p10, p50, p90, scenario_base, scenario_upside, scenario_downside, created_at
  (period_date is the month being forecast; horizon_months is 1 or 3; model_type is 'var' or
  'xgboost'; older forecasts are kept, so use the greatest period_date for the current one;
  target is 'cpi', 'unemployment_rate' or 'overnight_rate'; if the question names no model,
  return both and include model_type)
Forecast months lie in the future and have no indicator row yet, so never join model_forecasts
to the indicators table on period_date. Prefer querying a single table.
- marts.economic_health_score: period_date, score, component_scores, updated_at
  (score runs from 0 to 10, 5 is the historical average, higher is healthier)
cpi is an index level (2002 = 100). Inflation means cpi_yoy, the yearly percent change.
Indicators are published on different schedules, so recent rows contain NULLs. For the latest
value of an indicator, filter on that column IS NOT NULL (not on data_complete) and include
period_date in the result.
"""

_DANGEROUS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|CREATE|ALTER|TRUNCATE)\b|;",
    re.IGNORECASE,
)


def _is_safe_sql(query: str) -> bool:
    return not bool(_DANGEROUS.search(query))


class RAGUnavailableError(Exception):
    """The language model could not produce a reply."""


def _clean_sql(reply: str) -> str:
    """Strip markdown fences and the single trailing semicolon models tend to add."""
    sql = reply.strip().removeprefix("```sql").removesuffix("```").strip()
    return sql.removesuffix(";").rstrip()


async def _complete(system: str, user: str) -> str:
    try:
        response = await _client.chat.completions.create(
            model=_MODEL,
            max_completion_tokens=_MAX_COMPLETION_TOKENS,
            reasoning_effort="low",
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        )
    except GroqError as exc:
        logger.error("rag.llm_failed", model=_MODEL, error=str(exc))
        raise RAGUnavailableError from exc
    text = (response.choices[0].message.content or "").strip()
    if not text:
        logger.error("rag.llm_empty_reply", model=_MODEL)
        raise RAGUnavailableError
    return text


async def _classify(question: str) -> str:
    reply = await _complete(
        "Classify the question as 'sql' if it asks for specific data values, dates, "
        "or statistics that need a database query, or 'narrative' if it asks for "
        "analysis, explanation, or insight. "
        "Reply with only the word 'sql' or 'narrative'.",
        question,
    )
    return reply.lower()


async def _sql_answer(question: str) -> RAGResponse:
    reply = await _complete(
        "Generate a single read-only PostgreSQL SELECT query to answer the question. "
        f"Use only these tables:\n{_SCHEMA_CONTEXT}\n"
        "Reply with only the SQL query, no explanation, no markdown.",
        question,
    )
    sql = _clean_sql(reply)

    if not _is_safe_sql(sql):
        return RAGResponse(
            answer="I can only run read-only SELECT queries on the marts tables.",
            sources=["database"],
            query_type="sql",
        )

    try:
        async with db_connection_readonly() as conn:
            async with conn.cursor() as cur:
                await cur.execute(sql)
                rows = await cur.fetchmany(20)
                cols = [d[0] for d in (cur.description or [])]

        if not rows:
            answer = "No data found for that query."
        else:
            header = " | ".join(cols)
            body = "\n".join(" | ".join(str(v) for v in row) for row in rows)
            answer = f"{header}\n{'---' * len(cols)}\n{body}"
    except Exception as exc:
        logger.error("rag.sql_failed", sql=sql, error=str(exc))
        answer = "That query could not be run. Try rephrasing the question."

    return RAGResponse(answer=answer, sources=["database"], query_type="sql")


async def _narrative_answer(question: str) -> RAGResponse:
    chunks = await retrieve(question)
    if not chunks:
        return RAGResponse(
            answer=(
                "The methodology notes are still loading. "
                "Please try again in a minute."
            ),
            sources=[],
            query_type="narrative",
        )
    context = "\n\n".join(f"[{c['title']}]\n{c['text']}" for c in chunks)
    sources = [c["title"] for c in chunks]
    try:
        async with db_connection_readonly() as conn:
            context += f"\n\n[Latest data]\n{(await live_snapshot(conn)).as_text()}"
        sources.append("database")
    except Exception as exc:
        # Explanations still work without figures.
        logger.error("rag.snapshot_failed", error=str(exc))
    answer_text = await _complete(
        "Answer the question in 2 to 4 plain sentences, using only the provided context. "
        "Take every figure from [Latest data] and name its month. If the context does not "
        "answer the question, say so. Never calculate new figures or guess causes. No markdown.",
        f"Context:\n{context}\n\nQuestion: {question}",
    )
    return RAGResponse(
        answer=answer_text,
        sources=sources,
        query_type="narrative",
    )


async def answer(question: str) -> RAGResponse:
    query_type = await _classify(question)
    logger.info("rag.query", question=question[:80], type=query_type)
    if query_type == "sql":
        return await _sql_answer(question)
    return await _narrative_answer(question)
