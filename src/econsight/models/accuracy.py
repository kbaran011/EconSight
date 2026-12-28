"""Score replayed forecasts. Kept apart from the backtest so the API need not load the models."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, cast

import numpy as np
import pandas as pd
import psycopg
from scipy import stats

# Simple rules a model has to beat to be worth using.
BASELINES = ["no_change", "trend"]
MODELS = ["var", "xgboost"]


@dataclass(frozen=True)
class Score:
    model_type: str
    average_miss: float
    improvement: float | None = None  # vs the best simple rule; None for the rules themselves
    p_value: float | None = None


@dataclass(frozen=True)
class AccuracyTest:
    target: str
    horizon_months: int
    best_baseline: str
    scores: list[Score]  # most accurate first
    history: pd.DataFrame  # one row per month: actual, then each method's forecast

    @property
    def model_won(self) -> bool:
        return self.scores[0].model_type in MODELS


def diebold_mariano(model_errors: Any, baseline_errors: Any, horizon: int) -> float | None:
    """Two-sided p-value for equal average miss, or None when it cannot be computed.

    Uses the Harvey-Leybourne-Newbold small-sample correction. Forecasts more than one month
    ahead overlap, so their errors are correlated up to `horizon - 1` months apart.
    """
    d = np.abs(np.asarray(model_errors, float)) - np.abs(np.asarray(baseline_errors, float))
    n = len(d)
    if n < 12:
        return None
    dev = d - d.mean()
    autocov = [float(dev[k:] @ dev[: n - k]) / n for k in range(horizon)]
    variance = (autocov[0] + 2 * sum(autocov[1:])) / n
    if variance <= 0:
        return None
    correction = (n + 1 - 2 * horizon + horizon * (horizon - 1) / n) / n
    statistic = d.mean() / np.sqrt(variance) * np.sqrt(correction)
    return float(2 * stats.t.sf(abs(statistic), df=n - 1))


def score_predictions(predictions: pd.DataFrame) -> list[AccuracyTest]:
    """Compare each model with the better simple rule, per target and horizon."""
    tests = []
    for key, group in predictions.groupby(["target", "horizon_months"]):
        target, horizon = cast(tuple[str, int], key)
        history = group.pivot(index="target_date", columns="model_type", values="y_pred")
        actual = group.groupby("target_date")["y_true"].first()
        errors = history.sub(actual, axis=0)
        miss = {str(name): float(v) for name, v in errors.abs().mean().items()}
        best = min(BASELINES, key=lambda name: miss[name])
        scores = [Score(name, miss[name]) for name in BASELINES] + [
            Score(
                name,
                miss[name],
                1 - miss[name] / miss[best],
                diebold_mariano(errors[name], errors[best], int(horizon)),
            )
            for name in MODELS
        ]
        tests.append(
            AccuracyTest(
                target=target,
                horizon_months=int(horizon),
                best_baseline=best,
                scores=sorted(scores, key=lambda s: s.average_miss),
                history=history.assign(actual=actual),
            )
        )
    return tests


_COLUMNS = ["target", "horizon_months", "model_type", "target_date", "y_true", "y_pred"]


async def load_accuracy(conn: psycopg.AsyncConnection[Any]) -> list[AccuracyTest]:
    cur = await conn.execute(
        "SELECT target, horizon_months, model_type, target_date, y_true::float8, y_pred::float8 "
        "FROM marts.backtest_predictions"
    )
    return score_predictions(pd.DataFrame(await cur.fetchall(), columns=_COLUMNS))


_TARGETS = {
    "cpi": "CPI index (misses in index points, not percent)",
    "unemployment_rate": "Unemployment rate (misses in percentage points)",
    "overnight_rate": "Overnight rate (misses in percentage points)",
}
_METHODS = {
    "no_change": "the 'no change' rule",
    "trend": "the 'last year's trend continues' rule",
    "var": "VAR",
    "xgboost": "XGBoost",
}


def describe_accuracy(tests: list[AccuracyTest]) -> str:
    """Plain-text results for an LLM prompt, with every comparison already made."""
    if not tests:
        return ""
    months: list[date] = sorted(m for t in tests for m in t.history.index)
    rules = sum(not t.model_won for t in tests)
    lines = [
        f"Forecast accuracy, replaying past forecasts for {months[0]:%B %Y} to "
        f"{months[-1]:%B %Y}: simple rules were more accurate than both models in {rules} of "
        f"{len(tests)} comparisons."
    ]
    for t in tests:
        ranked = ", ".join(f"{_METHODS[s.model_type]} ({s.average_miss:.2f})" for s in t.scores)
        line = (
            f"{_TARGETS[t.target]}, {t.horizon_months} month(s) ahead, average miss from most to "
            f"least accurate: {ranked}."
        )
        if t.model_won:
            p = t.scores[0].p_value
            clear = p is not None and p < 0.05
            line += (
                " The model's lead is statistically significant."
                if clear
                else " The model's lead is small enough to be chance."
            )
        lines.append(line)
    return "\n".join(lines)
