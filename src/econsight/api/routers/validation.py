from __future__ import annotations

import psycopg
from fastapi import APIRouter, Depends

from econsight.api.dependencies import get_db_readonly
from econsight.api.schemas import AccuracyPoint, AccuracyResult, AccuracyScore
from econsight.models.accuracy import load_accuracy

router = APIRouter()


@router.get("/validation", response_model=list[AccuracyResult])
async def get_validation(
    conn: psycopg.AsyncConnection = Depends(get_db_readonly),
) -> list[AccuracyResult]:
    """How far past forecasts missed, next to simple rules. Empty until the backtest has run."""
    return [
        AccuracyResult(
            target=t.target,
            horizon_months=t.horizon_months,
            best_baseline=t.best_baseline,
            scores=[AccuracyScore(**vars(s)) for s in t.scores],
            history=[
                AccuracyPoint.model_validate(row)
                for row in t.history.rename_axis("month").reset_index().to_dict(orient="records")
            ],
        )
        for t in await load_accuracy(conn)
    ]
