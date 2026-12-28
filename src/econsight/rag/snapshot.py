from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

import psycopg

from econsight.models.accuracy import describe_accuracy, load_accuracy

_LABELS = {
    "cpi_yoy": "CPI inflation, yearly %",
    "unemployment_rate": "Unemployment rate, %",
    "overnight_rate": "Overnight rate, %",
    "bond_10yr": "10-year bond yield, %",
    "yield_spread": "Yield spread, percentage points",
    "cadusd": "CAD/USD",
    "score": "Health score, 0-10",
}

_DRIVERS = {
    "gdp": "GDP growth",
    "unemployment_rate": "unemployment",
    "cpi": "consumer inflation (CPI)",
    "ippi": "producer inflation (IPPI)",
    "overnight_rate": "the overnight rate",
    "bond_10yr": "the 10-year bond yield",
    "yield_spread": "the yield spread",
    "cadusd": "stability of the Canadian dollar",
}

_INDICATORS_SQL = """
    SELECT period_date, cpi_yoy, unemployment_rate, overnight_rate, bond_10yr, yield_spread, cadusd
    FROM marts.mart_monthly_macro_indicators
    ORDER BY period_date DESC LIMIT 15
"""
_SCORE_SQL = """
    SELECT period_date, score, component_scores FROM marts.economic_health_score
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
    drivers: dict[str, float] = field(default_factory=dict)  # latest z-score per component
    accuracy: str = ""  # how past forecasts did against simple rules

    def as_text(self) -> str:
        """Plain-text facts for an LLM prompt.

        Peaks, lows and directions are worked out here. Given the raw monthly figures instead,
        models misread them, for example naming the wrong month as the peak.
        """
        lines = [_describe(_LABELS[key], points) for key, points in self.series.items() if points]
        lines += self._rate_change()
        if self.drivers:
            ranked = sorted(self.drivers.items(), key=lambda kv: kv[1])
            low = [f"{_DRIVERS[k]} ({v:+.2f})" for k, v in ranked[:3] if v < 0]
            high = [f"{_DRIVERS[k]} ({v:+.2f})" for k, v in ranked[::-1][:3] if v > 0]
            lines.append(
                "What moves the latest health score, in standard deviations from average: "
                f"pulling it down most: {', '.join(low) or 'nothing'}; "
                f"pushing it up most: {', '.join(high) or 'nothing'}."
            )
        lines.append("Bank of Canada inflation target: 2.00%")
        for f in self.forecasts:
            band = f" (range {f.p10:.2f} to {f.p90:.2f})" if f.p10 is not None else ""
            lines.append(
                f"{f.model} forecast of {_LABELS[f.series]}, "
                f"for {f.month:%B %Y}: {f.point:.2f}{band}"
            )
        if self.accuracy:
            lines.append(self.accuracy)
        return "\n".join(lines)

    def _rate_change(self) -> list[str]:
        """What the yield spread did in the month of the latest overnight rate change."""
        rates = self.series.get("overnight_rate", [])
        spreads = dict(self.series.get("yield_spread", []))
        for (d0, r0), (d1, r1) in reversed(list(zip(rates, rates[1:]))):
            if r0 != r1 and d0 in spreads and d1 in spreads:
                verb = "rose" if r1 > r0 else "fell"
                s0, s1 = round(spreads[d0], 2), round(spreads[d1], 2)
                move = "narrowed" if s1 < s0 else "widened" if s1 > s0 else "stayed"
                return [
                    f"Latest overnight rate change: it {verb} from {r0:.2f}% to {r1:.2f}% in "
                    f"{d1:%B %Y}. That month the yield spread {move} from {s0:.2f} to {s1:.2f} "
                    "percentage points."
                ]
        return []


def _describe(label: str, points: Points) -> str:
    values = {d: round(v, 2) for d, v in points}
    last = max(values)
    now = values[last]

    def versus(month: date | None, name: str) -> str:
        if month not in values:
            return ""
        then = values[month]
        if then == now:
            return f"; unchanged from {name}"
        return f"; {'up' if now > then else 'down'} from {then:.2f} {name}"

    def months(target: float) -> str:
        return " and ".join(f"{d:%B %Y}" for d, v in sorted(values.items()) if v == target)

    previous = max((d for d in values if d < last), default=None)
    text = f"{label}: {now:.2f} in {last:%B %Y}"
    text += versus(previous, "the month before")
    text += versus(last.replace(year=last.year - 1), "a year earlier")
    high, low = max(values.values()), min(values.values())
    if high != low:
        text += (
            f"; since {min(values):%B %Y} the highest was {high:.2f} ({months(high)}) "
            f"and the lowest was {low:.2f} ({months(low)})"
        )
    return text + "."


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
    series["score"] = [(d, float(v)) for d, v, _ in scores]
    return Snapshot(
        series,
        [f for f in map(_forecast, forecasts) if f is not None],
        {k: float(v) for k, v in scores[-1][2].items()} if scores else {},
        describe_accuracy(await load_accuracy(conn)),
    )
