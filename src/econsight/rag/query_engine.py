from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from groq import AsyncGroq, GroqError

from econsight.api.schemas import RAGResponse
from econsight.config import get_logger, settings
from econsight.db.connection import db_connection_readonly
from econsight.rag.retriever import retrieve
from econsight.rag.snapshot import live_snapshot

logger = get_logger(__name__)

# No SDK retries: a rate-limited call should move to the next model, not wait.
_client = AsyncGroq(api_key=settings.groq_api_key, max_retries=0)
# Groq counts each model's daily allowance separately. The small model handles sorting and
# SQL well, but described trends backwards in explanations, so it never writes those.
_LARGE = "openai/gpt-oss-120b"
_SMALL = "openai/gpt-oss-20b"
# Reasoning tokens count toward this limit, so a tight cap yields an empty reply.
# Groq also counts the whole allowance against the per-minute limit, so it is not set higher.
_MAX_COMPLETION_TOKENS = 1024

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
period_date in the result. Select only the columns that answer the question, never *,
and keep their names; alias only calculated values.
"""

_DANGEROUS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|CREATE|ALTER|TRUNCATE)\b|;",
    re.IGNORECASE,
)


def _is_safe_sql(query: str) -> bool:
    return not bool(_DANGEROUS.search(query))


class _UnsavedResponse(RAGResponse):
    """A reply not worth reusing, such as an error message."""


class RAGUnavailableError(Exception):
    """The language model could not produce a reply."""


def _clean_sql(reply: str) -> str:
    """Strip markdown fences and the single trailing semicolon models tend to add."""
    sql = reply.strip().removeprefix("```sql").removesuffix("```").strip()
    return sql.removesuffix(";").rstrip()


async def _complete(system: str, user: str, models: tuple[str, ...]) -> str:
    """Reply from the first model that can give one."""
    for model in models:
        try:
            response = await _client.chat.completions.create(
                model=model,
                max_completion_tokens=_MAX_COMPLETION_TOKENS,
                reasoning_effort="low",
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            )
        except GroqError as exc:
            logger.error("rag.llm_failed", model=model, error=str(exc))
            continue
        text = (response.choices[0].message.content or "").strip()
        if text:
            return text
        logger.error("rag.llm_empty_reply", model=model)
    raise RAGUnavailableError


_YEAR = re.compile(r"\b(19|20)\d\d\b")
_EXPLAIN = re.compile(
    r"^(why|explain|describe|how (has|have|does|do|did|accurate|reliable))\b"
    r"|^what (does|do)\b.*\b(mean|indicate|measure|show)\b"
    r"|\btrend"
    r"|\b(higher|lower|better|worse|more|less) than\b"
    r"|^(is|are)\b.*\b(rising|falling|improving|worsening|increasing|decreasing)\b",
    re.IGNORECASE,
)
_LOOKUP = re.compile(
    r"^(what|when|which)\b.*\b((19|20)\d\d|latest|highest|lowest|average)\b", re.IGNORECASE
)
_NEEDS_REASONING = re.compile(
    r"\b(why|how|cause[sd]?|reasons?|affect(s|ed)?|impact|mean(s|ing)?|explain)\b", re.IGNORECASE
)


def _route(question: str) -> str | None:
    """Sort obvious questions without spending a model request; None if unsure."""
    q = question.strip()
    if _EXPLAIN.search(q):
        # Explanations only see about a year of figures, so a named year needs a closer look.
        return None if _YEAR.search(q) else "narrative"
    if _LOOKUP.search(q) and not _NEEDS_REASONING.search(q):
        return "sql"
    return None


async def _classify(question: str) -> str:
    reply = await _complete(
        "Classify the question as 'sql' if it asks for specific data values, dates, "
        "or statistics that need a database query, or 'narrative' if it asks for "
        "analysis, explanation, or insight. "
        "Reply with only the word 'sql' or 'narrative'.",
        question,
        (_SMALL, _LARGE),
    )
    return reply.lower()


_COLUMN_NAMES = {
    "period_date": "Month",
    "cpi": "CPI (2002 = 100)",
    "cpi_yoy": "Inflation, yearly %",
    "gdp": "GDP, $ millions",
    "unemployment_rate": "Unemployment rate, %",
    "overnight_rate": "Overnight rate, %",
    "bond_10yr": "10-year bond yield, %",
    "yield_spread": "Yield spread, percentage points",
    "cadusd": "CAD/USD",
    "ippi": "IPPI",
    "m2pp": "M2++, $ millions",
    "score": "Health score, 0-10",
    "model_type": "Model",
    "horizon_months": "Months ahead",
    "point_forecast": "Forecast",
    "p10": "P10",
    "p50": "P50",
    "p90": "P90",
}
_VALUE_NAMES = {"var": "VAR", "xgboost": "XGBoost", "cpi": "CPI (2002 = 100)"}


def _format_value(column: str, value: object) -> str:
    if value is None:
        return "no data"
    if isinstance(value, date):
        return f"{value:%B %Y}" if column == "period_date" else f"{value:%Y-%m-%d}"
    if isinstance(value, int | float | Decimal) and not isinstance(value, bool):
        number = float(value)
        digits = 4 if abs(number) < 1 else 0 if abs(number) >= 10_000 else 2
        text = f"{number:,.{digits}f}"
        return text.rstrip("0").rstrip(".") if "." in text else text
    return _VALUE_NAMES.get(str(value), str(value).replace("_", " "))


def _format_rows(columns: list[str], rows: list[tuple[object, ...]]) -> str:
    """One 'name: value' line per column for a single row, otherwise one line per row."""
    names = [_COLUMN_NAMES.get(c, c.replace("_", " ").capitalize()) for c in columns]
    cells = [[_format_value(c, v) for c, v in zip(columns, row)] for row in rows]
    if len(cells) == 1:
        return "\n".join(f"{n}: {v}" for n, v in zip(names, cells[0]))
    return "\n".join(" | ".join(line) for line in [names, *cells])


async def _sql_answer(question: str) -> RAGResponse:
    reply = await _complete(
        "Generate a single read-only PostgreSQL SELECT query to answer the question. "
        f"Use only these tables:\n{_SCHEMA_CONTEXT}\n"
        "Reply with only the SQL query, no explanation, no markdown.",
        question,
        (_LARGE, _SMALL),
    )
    sql = _clean_sql(reply)

    if not _is_safe_sql(sql):
        return _UnsavedResponse(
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
            answer = _format_rows(cols, rows)
    except Exception as exc:
        logger.error("rag.sql_failed", sql=sql, error=str(exc))
        return _UnsavedResponse(
            answer="That query could not be run. Try rephrasing the question.",
            sources=["database"],
            query_type="sql",
        )

    return RAGResponse(answer=answer, sources=["database"], query_type="sql")


async def _narrative_answer(question: str) -> RAGResponse:
    chunks = await retrieve(question)
    if not chunks:
        return _UnsavedResponse(
            answer=(
                "The methodology notes are still loading. "
                "Please try again in a minute."
            ),
            sources=[],
            query_type="narrative",
        )
    context = "\n\n".join(f"[{c['title']}]\n{c['text']}" for c in chunks)
    sources = [c["title"] for c in chunks]
    has_figures = False
    try:
        async with db_connection_readonly() as conn:
            context += f"\n\n[Latest data]\n{(await live_snapshot(conn)).as_text()}"
        sources.append("database")
        has_figures = True
    except Exception as exc:
        # Explanations still work without figures.
        logger.error("rag.snapshot_failed", error=str(exc))
    answer_text = await _complete(
        "Answer the question in 2 to 4 plain sentences, using only the provided context. "
        "If asked what a measure means, first define it: what it combines and how to read it. "
        "For a comparison, give both figures. "
        "Take every current figure from [Latest data], including highs, lows and whether "
        "something rose or fell, and name its month. If the context does not answer the "
        "question, say that EconSight does not cover it. Never calculate new figures, guess "
        "causes, or mention 'the context'. No markdown.",
        f"Context:\n{context}\n\nQuestion: {question}",
        (_LARGE,),
    )
    response_type = RAGResponse if has_figures else _UnsavedResponse
    return response_type(answer=answer_text, sources=sources, query_type="narrative")


# The date is included because questions such as "last month" depend on it.
_DATA_VERSION_SQL = """
    SELECT CURRENT_DATE,
           (SELECT max(updated_at) FROM marts.mart_monthly_macro_indicators),
           (SELECT max(updated_at) FROM marts.economic_health_score),
           (SELECT max(created_at) FROM marts.model_forecasts)
"""
_CACHE_SIZE = 200
_cache: dict[str, RAGResponse] = {}
_cache_version: object = None


async def _data_version() -> object:
    """Changes whenever the data does; None if it cannot be read."""
    try:
        async with db_connection_readonly() as conn:
            return await (await conn.execute(_DATA_VERSION_SQL)).fetchone()
    except Exception as exc:
        logger.error("rag.data_version_failed", error=str(exc))
        return None


async def answer(question: str) -> RAGResponse:
    global _cache_version
    version = await _data_version()
    if version != _cache_version:
        _cache.clear()
        _cache_version = version

    key = " ".join(question.lower().split()).rstrip("?!. ")
    if version is not None and key in _cache:
        logger.info("rag.cache_hit", question=question[:80])
        return _cache[key]

    query_type = _route(question) or await _classify(question)
    logger.info("rag.query", question=question[:80], type=query_type)
    handler = _sql_answer if query_type == "sql" else _narrative_answer
    response = await handler(question)

    # Skip saving if the data changed while the answer was being written.
    reusable = version is not None and version == _cache_version
    if reusable and not isinstance(response, _UnsavedResponse):
        if len(_cache) >= _CACHE_SIZE:
            _cache.pop(next(iter(_cache)))  # oldest first
        _cache[key] = response
    return response
