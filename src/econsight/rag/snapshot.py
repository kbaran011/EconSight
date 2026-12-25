from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

import psycopg

_LABELS = {
    "cpi_yoy": "CPI inflation, yearly %",
    "unemployment_rate": "Unemployment rate, %",
    "overnight_rate": "Overnight rate, %",
    "bond_10yr": "10-year bond yield, %",
    "yield_spread": "Yield spread, percentage points",
    "cadusd": "CAD/USD",
    "score": "Health score, 0-10",
}

_INDICATORS_SQL = """
    SELECT period_date, cpi_yoy, unemployment_rate, overnight_rate, bond_10yr, yield_spread, cadusd
    FROM marts.mart_monthly_macro_indicators
    ORDER BY period_date DESC LIMIT 15
"""
_SCORE_SQL = """
    SELECT period_date, score FROM marts.economic_health_score
    ORDER BY period_date DESC LIMIT 15
"""
_FORECAST_SQL = """
    SELECT DISTINCT ON (f.target, f.horizon_months, f.model_type)
           f.target, f.model_type, f.period_date, f.point_forecast, f.p10, f.p90, m.cpi
    FROM marts.model_forecasts f
    LEFT JOIN marts.mart_monthly_macro_indicators m
           ON m.period_date = f.period_date - INTERVAL '1 year'
    ORDER BY f.target, f.horizon_months, f.model_type, f.period_date DESC
"""


Points = list[tuple[date, float]]


@dataclass
class Forecast:
    series: str  # a key of Snapshot.series
    model: str
    month: date
    point: float
    p10: float | None
    p90: float | None


@dataclass
class Snapshot:
    series: dict[str, Points]  # oldest first, months without a value left out
    forecasts: list[Forecast]

    def as_text(self) -> str:
        """Plain text for an LLM prompt."""
        lines = [
            f"{_LABELS[key]}: " + ", ".join(f"{d:%Y-%m}: {v:.2f}" for d, v in points)
            for key, points in self.series.items()
        ]
        lines.append("Bank of Canada inflation target: 2.00%")
        for f in self.forecasts:
            band = f" (range {f.p10:.2f} to {f.p90:.2f})" if f.p10 is not None else ""
            lines.append(
                f"{f.model} forecast of {_LABELS[f.series]}, "
                f"for {f.month:%Y-%m}: {f.point:.2f}{band}"
            )
        return "\n".join(lines)


def _forecast(row: tuple[Any, ...]) -> Forecast | None:
    target, model, month, *raw, cpi_year_ago = row
    values = [None if v is None else float(v) for v in raw]
    if target == "cpi":
        # Quote inflation, not the index: left to itself, an LLM makes up the conversion.
        if cpi_year_ago is None:
            return None
        target = "cpi_yoy"
        values = [None if v is None else (v / float(cpi_year_ago) - 1) * 100 for v in values]
    point, p10, p90 = values
    assert point is not None  # NOT NULL in the schema
    return Forecast(target, model, month, point, p10, p90)


async def live_snapshot(conn: psycopg.AsyncConnection) -> Snapshot:
    """The past year of readings and the current forecasts."""
    rows = (await (await conn.execute(_INDICATORS_SQL)).fetchall())[::-1]
    scores = (await (await conn.execute(_SCORE_SQL)).fetchall())[::-1]
    forecasts = await (await conn.execute(_FORECAST_SQL)).fetchall()

    series = {
        key: [(r[0], float(r[i])) for r in rows if r[i] is not None]
        for i, key in enumerate(list(_LABELS)[:-1], start=1)
    }
    series["score"] = [(d, float(v)) for d, v in scores]
    return Snapshot(series, [f for f in map(_forecast, forecasts) if f is not None])
