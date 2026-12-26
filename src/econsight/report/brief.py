from __future__ import annotations

import asyncio
import string

import psycopg

from econsight.config import get_logger
from econsight.rag.snapshot import Snapshot, live_snapshot

logger = get_logger(__name__)

_INDICATOR_NAMES = {
    "gdp": "GDP growth",
    "unemployment_rate": "Unemployment rate",
    "cpi": "Consumer inflation (CPI)",
    "ippi": "Producer inflation (IPPI)",
    "overnight_rate": "Overnight rate",
    "bond_10yr": "10-year bond yield",
    "yield_spread": "Yield spread",
    "cadusd": "Canadian dollar stability",
}
_FORECAST_NAMES = {
    "cpi": "CPI (2002 = 100)",
    "unemployment_rate": "Unemployment rate, %",
    "overnight_rate": "Overnight rate, %",
}

_OUTLOOK_SERIES = {
    "cpi_yoy": "Inflation",
    "unemployment_rate": "The unemployment rate",
    "overnight_rate": "The Bank of Canada overnight rate",
}

_BRIEF_CSS_TMPL = string.Template("""
@page { size: A4; margin: 1.8cm; }
body {
  font-family: 'Helvetica Neue', Helvetica, Arial, sans-serif;
  margin: 0; color: #1a1a2e; font-size: 13px;
}
h1 { font-size: 28px; color: #16213e; border-bottom: 3px solid #0f3460; padding-bottom: 10px; }
h2 { font-size: 18px; color: #0f3460; margin-top: 20px; }
.score { font-size: 56px; font-weight: bold; color: $score_color; }
.delta { font-size: 18px; color: #555; }
table { border-collapse: collapse; width: 100%; margin-top: 10px; }
th { background: #0f3460; color: white; padding: 7px 10px; text-align: left; }
td { padding: 6px 10px; border-bottom: 1px solid #ddd; }
tr:nth-child(even) { background: #f8f9fa; }
.outlook { background: #eef2ff; border-left: 4px solid #0f3460; padding: 14px; margin-top: 14px; }
""")


def _score_color(score: float) -> str:
    if score >= 7:
        return "#16a34a"
    if score >= 5:
        return "#d97706"
    return "#dc2626"


def _render_brief_html(
    month_label: str,
    latest_score: float,
    score_delta: float,
    risk_indicators: list[tuple[str, float, str]],
    forecasts: list[tuple[str, float, float, float, float]],
    outlook_paragraph: str,
) -> str:
    delta_sign = "+" if score_delta >= 0 else ""
    risk_rows = "".join(
        f"<tr><td>{_INDICATOR_NAMES.get(name, name)}</td>"
        f"<td>{value:+.2f}</td><td>{trend}</td></tr>"
        for name, value, trend in risk_indicators
    )
    forecast_rows = "".join(
        f"<tr><td>{name}</td><td>{v1:.2f}</td><td>{v3:.2f}</td>"
        f"<td>{x1:.2f}</td><td>{x3:.2f}</td></tr>"
        for name, v1, v3, x1, x3 in forecasts
    )
    outlook_section = (
        f'<h2>Economic Outlook</h2>\n<div class="outlook">{outlook_paragraph}</div>'
        if outlook_paragraph
        else ""
    )
    css = _BRIEF_CSS_TMPL.substitute(score_color=_score_color(latest_score))
    return f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><style>{css}</style></head>
<body>
<h1>EconSight — Canadian Economic Outlook</h1>
<p style="color:#666;font-size:14px;margin-top:-8px">{month_label}</p>

<h2>Economic Health Score</h2>
<div class="score">{latest_score:.1f}<span style="font-size:24px">/10</span></div>
<div class="delta">{delta_sign}{score_delta:.1f} from prior month</div>

<h2>Key Risk Indicators</h2>
<table>
<tr><th>Indicator</th><th>Std. Devs from Average</th><th>Reading</th></tr>
{risk_rows}
</table>

<h2>Forecast Summary</h2>
<table>
<tr><th>Target</th><th>VAR 1 mo</th><th>VAR 3 mo</th><th>XGBoost 1 mo</th><th>XGBoost 3 mo</th></tr>
{forecast_rows}
</table>
{outlook_section}
</body>
</html>"""


def _build_outlook(snapshot: Snapshot) -> str:
    """Fixed wording filled from the data. An LLM version sometimes reversed a trend."""
    sentences = []
    for key, name in _OUTLOOK_SERIES.items():
        points = dict(snapshot.series.get(key, []))
        if not points:
            continue
        month = max(points)
        now = round(points[month], 2)
        text = f"{name} was {now:.2f}% in {month:%B %Y}"
        before = points.get(month.replace(year=month.year - 1))
        if before is not None:
            before = round(before, 2)
            if now == before:
                text += ", unchanged from a year earlier"
            else:
                text += f", {'up' if now > before else 'down'} from {before:.2f}% a year earlier"
        sentences.append(text + ".")
        ahead = [
            f for f in snapshot.forecasts
            if f.series == key and f.model == "xgboost" and f.month > month and f.p10 is not None
        ]
        if ahead:
            f = max(ahead, key=lambda f: f.month)
            sentences.append(
                f"XGBoost puts it at {f.point:.2f}% in {f.month:%B %Y}, "
                f"with a P10\u2013P90 range of {f.p10:.2f}% to {f.p90:.2f}%."
            )
    return " ".join(sentences)


async def generate_brief(conn: psycopg.AsyncConnection) -> bytes:
    async with conn.cursor() as cur:
        await cur.execute(
            "SELECT period_date, score FROM marts.economic_health_score "
            "ORDER BY period_date DESC LIMIT 2"
        )
        score_rows = await cur.fetchall()
        await cur.execute(
            "SELECT DISTINCT ON (target, horizon_months, model_type) "
            "target, horizon_months, model_type, point_forecast "
            "FROM marts.model_forecasts "
            "ORDER BY target, horizon_months, model_type, period_date DESC"
        )
        forecast_rows = await cur.fetchall()
        await cur.execute(
            "SELECT component_scores FROM marts.economic_health_score "
            "ORDER BY period_date DESC LIMIT 1"
        )
        comp_row = await cur.fetchone()

    latest_score = float(score_rows[0][1]) if score_rows else 5.0
    prev_score = float(score_rows[1][1]) if len(score_rows) > 1 else latest_score
    delta = latest_score - prev_score
    month_label = f"{score_rows[0][0]:%B %Y}" if score_rows else "N/A"

    comp_scores: dict[str, float] = {}
    if comp_row and comp_row[0]:
        comp_scores = {k: float(v) for k, v in comp_row[0].items()}

    risk_indicators = sorted(comp_scores.items(), key=lambda x: x[1])[:3]
    risk_list = [
        (k, v, "Weaker than average" if v < 0 else "Stronger than average")
        for k, v in risk_indicators
    ]

    # SQL column order: target(0), horizon_months(1), model_type(2), point_forecast(3)
    var_1m: dict[str, float] = {}
    var_3m: dict[str, float] = {}
    xgb_1m: dict[str, float] = {}
    xgb_3m: dict[str, float] = {}
    for row in forecast_rows:
        target, horizon, model, pf = str(row[0]), int(row[1]), str(row[2]), float(row[3])
        if model == "var" and horizon == 1:
            var_1m[target] = pf
        elif model == "var" and horizon == 3:
            var_3m[target] = pf
        elif model == "xgboost" and horizon == 1:
            xgb_1m[target] = pf
        elif model == "xgboost" and horizon == 3:
            xgb_3m[target] = pf

    fc_table = [
        (
            _FORECAST_NAMES[t],
            var_1m.get(t, 0.0), var_3m.get(t, 0.0),
            xgb_1m.get(t, 0.0), xgb_3m.get(t, 0.0),
        )
        for t in _FORECAST_NAMES
    ]

    outlook = _build_outlook(await live_snapshot(conn))
    html = _render_brief_html(month_label, latest_score, delta, risk_list, fc_table, outlook)

    def _render_pdf() -> bytes:
        from weasyprint import HTML  # lazy import — requires GTK at runtime only
        return bytes(HTML(string=html).write_pdf())

    return await asyncio.to_thread(_render_pdf)
