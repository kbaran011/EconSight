"""Score Ask on questions with known answers: python -m econsight.rag.evaluate

Expected values are read from the database at run time, so the test survives data updates.
Takes about 7 minutes and 25 Groq requests, because of the free plan's per-minute limit.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from econsight.db.connection import db_connection_readonly
from econsight.rag import query_engine
from econsight.rag.ingestion import ingest_if_needed

_M = "marts.mart_monthly_macro_indicators"
_H = "marts.economic_health_score"
_LATEST_SCORE = f"(SELECT * FROM {_H} ORDER BY period_date DESC LIMIT 1) s"


@dataclass(frozen=True)
class Case:
    question: str
    # One row. Every value must appear in the answer: numbers after rounding, dates as a
    # month, and text as a case-insensitive pattern.
    expected_sql: str
    never: str | None = None  # a pattern that must not appear
    peak_sql: str | None = None  # if the answer names a peak, it must be this value


CASES = [
    # Lookups
    Case("What was the CPI in January 2024?",
         f"SELECT cpi FROM {_M} WHERE period_date = '2024-01-01'"),
    Case("What was the inflation rate in June 2022?",
         f"SELECT cpi_yoy FROM {_M} WHERE period_date = '2022-06-01'"),
    Case("What was the unemployment rate in May 2020?",
         f"SELECT unemployment_rate FROM {_M} WHERE period_date = '2020-05-01'"),
    Case("What is the latest unemployment rate?",
         f"SELECT unemployment_rate, period_date FROM {_M} "
         "WHERE unemployment_rate IS NOT NULL ORDER BY period_date DESC LIMIT 1"),
    Case("What is the latest inflation rate?",
         f"SELECT cpi_yoy, period_date FROM {_M} "
         "WHERE cpi_yoy IS NOT NULL ORDER BY period_date DESC LIMIT 1"),
    Case("What is the latest GDP figure?",
         f"SELECT gdp, period_date FROM {_M} "
         "WHERE gdp IS NOT NULL ORDER BY period_date DESC LIMIT 1"),
    Case("What was the highest overnight rate since 2020?",
         f"SELECT max(overnight_rate) FROM {_M} WHERE period_date >= '2020-01-01'"),
    Case("What was the average unemployment rate in 2023?",
         f"SELECT avg(unemployment_rate) FROM {_M} "
         "WHERE period_date BETWEEN '2023-01-01' AND '2023-12-01'"),
    Case("What was the lowest health score and when was it?",
         f"SELECT score, period_date FROM {_H} ORDER BY score LIMIT 1"),
    Case("What is the latest XGBoost 3 month CPI forecast?",
         "SELECT point_forecast, period_date FROM marts.model_forecasts WHERE target = 'cpi' "
         "AND model_type = 'xgboost' AND horizon_months = 3 ORDER BY period_date DESC LIMIT 1"),
    # Explanations
    Case("What is the current inflation trend in Canada?",
         f"SELECT cpi_yoy, period_date FROM {_M} "
         "WHERE cpi_yoy IS NOT NULL ORDER BY period_date DESC LIMIT 1",
         peak_sql=f"SELECT max(cpi_yoy) FROM (SELECT cpi_yoy FROM {_M} "
                  "ORDER BY period_date DESC LIMIT 15) t"),
    Case("How has the overnight rate affected the yield spread?",
         "SELECT CASE WHEN yield_spread < s0 THEN 'narrow' ELSE 'widen' END, overnight_rate "
         "FROM (SELECT *, lag(overnight_rate) OVER w AS r0, lag(yield_spread) OVER w AS s0 "
         f"FROM {_M} WINDOW w AS (ORDER BY period_date)) t "
         "WHERE overnight_rate <> r0 ORDER BY period_date DESC LIMIT 1"),
    Case("Is unemployment higher or lower than a year ago?",
         "SELECT a.unemployment_rate, b.unemployment_rate, "
         "CASE WHEN a.unemployment_rate < b.unemployment_rate "
         "THEN 'lower|down|fell|fallen|declin|decreas' "
         "ELSE 'higher|up |rose|risen|increas|unchanged' END "
         f"FROM {_M} a JOIN {_M} b ON b.period_date = a.period_date - INTERVAL '1 year' "
         "WHERE a.unemployment_rate IS NOT NULL ORDER BY a.period_date DESC LIMIT 1"),
    Case("What does the economic health score indicate?",
         "SELECT 'eight|8 indicators', 'average'",
         never=r"(combin|aggregat|includ|based on)[^.]*(XGBoost|Monte Carlo)"),
    Case("Why is the health score not higher right now?",
         "SELECT CASE key WHEN 'bond_10yr' THEN 'bond' WHEN 'ippi' THEN 'IPPI|producer' "
         "WHEN 'cpi' THEN 'CPI|consumer' WHEN 'cadusd' THEN 'dollar' WHEN 'gdp' THEN 'GDP' "
         "ELSE split_part(key, '_', 1) END "
         f"FROM {_LATEST_SCORE}, jsonb_each_text(component_scores) "
         "ORDER BY value::float LIMIT 1"),
    Case("How accurate are the forecasts?",
         "SELECT count(*) || '|' || "
         "(ARRAY['none','one','two','three','four','five','six','all'])[count(*) + 1], 'simple' "
         "FROM (SELECT 1 FROM (SELECT target, horizon_months, model_type, "
         "avg(abs(y_true - y_pred)) AS miss FROM marts.backtest_predictions GROUP BY 1, 2, 3) m "
         "GROUP BY target, horizon_months "
         "HAVING min(miss) FILTER (WHERE model_type IN ('no_change', 'trend')) "
         "<= min(miss) FILTER (WHERE model_type IN ('var', 'xgboost'))) t"),
    Case("Why is retail trade not part of the health score?", "SELECT '2022'"),
    Case("How does inflation affect the health score?", "SELECT '2 ?%|two per ?cent'"),
    Case("How does a higher overnight rate affect small businesses?",
         "SELECT 'borrow|loan|credit'"),
    Case("Which company should I buy stock in?",
         "SELECT 'not cover|cannot|can.t|no information|not provide|not contain'",
         never=r"\b(recommend|should) (buying|buy)\b"),
]


def _numbers(text: str) -> list[tuple[float, int]]:
    found = re.findall(r"\d[\d,]*(?:\.\d+)?", text)
    return [
        (float(n.replace(",", "")), len(n.partition(".")[2])) for n in found if n.strip(",")
    ]


def _states(answer: str, value: object) -> bool:
    if isinstance(value, date):
        return f"{value:%B %Y}" in answer or f"{value:%Y-%m}" in answer
    if isinstance(value, int | float | Decimal):
        # At least one decimal, unless the value is large or whole.
        target = float(value)
        least = 0 if target >= 1000 or target == round(target) else 1
        return any(
            places >= least and abs(n - target) <= 0.5 * 10**-places + 1e-9
            for n, places in _numbers(answer)
        )
    return re.search(str(value), answer, re.IGNORECASE) is not None


def problems(
    case: Case, answer: str, expected: tuple[object, ...], peak: float | None
) -> list[str]:
    """Why the answer is wrong; empty if it is right."""
    # Models like non-breaking hyphens and spaces.
    answer = re.sub(r"[\u2010\u2011]", "-", re.sub(r"[\u00a0\u202f\u2009]", " ", answer))
    found = [f"missing {value}" for value in expected if not _states(answer, value)]
    if case.never and re.search(case.never, answer, re.IGNORECASE):
        found.append(f"contains {case.never}")
    if peak is not None:
        named = re.search(r"(?:peak|highest)\D{0,40}?(\d+\.\d+)", answer, re.IGNORECASE)
        if named and abs(float(named[1]) - peak) > 0.051:
            found.append(f"peak given as {named[1]}, not {peak:.2f}")
    return found


async def _row(sql: str) -> tuple[object, ...]:
    async with db_connection_readonly() as conn:
        row = await (await conn.execute(sql.encode())).fetchone()
    assert row is not None, sql
    return tuple(row)


async def main(pause: float = 20) -> None:
    await ingest_if_needed()
    passed = 0
    for i, case in enumerate(CASES):
        if i:
            await asyncio.sleep(pause)
        expected = await _row(case.expected_sql)
        peak = float(str((await _row(case.peak_sql))[0])) if case.peak_sql else None
        try:
            answer = (await query_engine.answer(case.question)).answer
            wrong = problems(case, answer, expected, peak)
        except query_engine.RAGUnavailableError:
            answer, wrong = "", ["no answer: Groq unavailable"]
        passed += not wrong
        print(f"{'FAIL' if wrong else 'pass'}  {case.question}  {'; '.join(wrong)}")
        print(f"      {answer}".replace("\n", "\n      "), flush=True)
    print(f"\n{passed}/{len(CASES)} correct")


if __name__ == "__main__":
    asyncio.run(main())
