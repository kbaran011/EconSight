from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date
from typing import Any

import pandas as pd
import psycopg

from econsight.config import configure_logging, get_logger
from econsight.db.connection import db_connection
from econsight.models.features import build_feature_matrix, load_monthly
from econsight.models.var_model import VARModel
from econsight.models.xgb_model import HORIZONS, TARGETS, XGBForecastModel

_MIN_MONTHS = 48  # the VAR cannot choose between 12 lags with much less history


@dataclass(frozen=True)
class Prediction:
    target: str
    horizon_months: int
    model_type: str
    origin_date: date
    target_date: date
    y_true: float
    y_pred: float


def walk_forward(levels: pd.DataFrame, X: pd.DataFrame, horizon: int) -> list[Prediction]:
    """Replay past forecasts: at each origin, fit on what was known then and predict ahead.

    `levels` and `X` must be consecutive months. Every method is scored on the same months, and
    a failed fit raises instead of being skipped, so no method can dodge a hard month.
    """
    levels = levels.loc[X.index[0] :]
    results: list[Prediction] = []
    for i in range(max(len(X) // 2, _MIN_MONTHS), len(X) - horizon):
        known = levels.iloc[: i + 1]
        now = known.iloc[-1]
        var = VARModel()
        var.fit(known)
        var_levels = var.predict_levels({t: float(now[t]) for t in TARGETS}, [horizon])[horizon]
        for target in TARGETS:
            # The newest training target is the value published at this origin.
            train_end = i - horizon + 1
            y = levels[target].shift(-horizon)
            xgb = XGBForecastModel(target=target, horizon=horizon)
            yearly_change = float(now[target]) - float(known[target].iloc[-13])
            predictions = {
                "no_change": float(now[target]),
                "trend": float(now[target]) + yearly_change * horizon / 12,
                "var": var_levels[target],
                "xgboost": xgb.fit_predict(X.iloc[:train_end], y.iloc[:train_end], X.iloc[[i]]),
            }
            results += [
                Prediction(
                    target=target,
                    horizon_months=horizon,
                    model_type=name,
                    origin_date=X.index[i],
                    target_date=levels.index[i + horizon],
                    y_true=float(levels[target].iloc[i + horizon]),
                    y_pred=predicted,
                )
                for name, predicted in predictions.items()
            ]
    return results


_INSERT = """
    INSERT INTO marts.backtest_predictions
        (target, horizon_months, model_type, origin_date, target_date, y_true, y_pred)
    VALUES (%s, %s, %s, %s, %s, %s, %s)
"""


async def replace_predictions(
    conn: psycopg.AsyncConnection[Any], predictions: list[Prediction]
) -> None:
    """Swap the whole history, so results from different runs or data never mix."""
    async with conn.cursor() as cur:
        await cur.execute("DELETE FROM marts.backtest_predictions")
        await cur.executemany(
            _INSERT,
            [
                (p.target, p.horizon_months, p.model_type, p.origin_date, p.target_date,
                 p.y_true, p.y_pred)
                for p in predictions
            ],
        )


async def run_backtest() -> None:
    configure_logging()
    async with db_connection() as conn:
        monthly = await load_monthly(conn)
    X = build_feature_matrix(monthly)
    predictions = [
        p for h in HORIZONS for p in walk_forward(monthly.loc[: X.index[-1]], X, h)
    ]
    async with db_connection() as conn:
        await replace_predictions(conn, predictions)
        await conn.commit()
    get_logger(__name__).info("backtest.done", predictions=len(predictions))


if __name__ == "__main__":
    asyncio.run(run_backtest())
