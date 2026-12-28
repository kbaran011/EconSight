from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pandas as pd
import pytest

from econsight.models import backtest
from econsight.models.accuracy import (
    BASELINES,
    MODELS,
    describe_accuracy,
    diebold_mariano,
    score_predictions,
)
from econsight.models.features import build_feature_matrix, to_monthly_inputs
from econsight.models.forecaster import _add_months
from tests.test_models.test_monthly_forecasts import raw_mart


def _inputs(n: int = 78) -> tuple[pd.DataFrame, pd.DataFrame]:
    levels = to_monthly_inputs(raw_mart(n))
    X = build_feature_matrix(levels)
    return levels.loc[: X.index[-1]], X


def test_every_method_is_scored_on_the_same_months() -> None:
    levels, X = _inputs()
    preds = backtest.walk_forward(levels, X, 3)
    months = {
        (p.target, m): {q.target_date for q in preds if (q.target, q.model_type) == (p.target, m)}
        for p in preds
        for m in BASELINES + MODELS
    }
    assert len(set(map(frozenset, months.values()))) == 1
    assert all(p.target_date == _add_months(p.origin_date, 3) for p in preds)
    assert all(p.y_true == levels[p.target][p.target_date] for p in preds)


def test_forecasts_ignore_everything_after_their_origin() -> None:
    levels, X = _inputs()
    before = backtest.walk_forward(levels, X, 3)
    origin = before[0].origin_date
    changed_levels, changed_X = levels.copy(), X.copy()
    changed_levels.loc[changed_levels.index > origin] += 50
    changed_X.loc[changed_X.index > origin] += 50
    after = backtest.walk_forward(changed_levels, changed_X, 3)
    first = [p.y_pred for p in before if p.origin_date == origin]
    assert first == [p.y_pred for p in after if p.origin_date == origin]


def test_a_failed_fit_is_not_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backtest.VARModel, "fit", MagicMock(side_effect=ValueError("no fit")))
    with pytest.raises(ValueError, match="no fit"):
        backtest.walk_forward(*_inputs(), 1)


def _predictions(misses: dict[str, float], n: int = 24) -> pd.DataFrame:
    rng = np.random.default_rng(0)
    return pd.DataFrame(
        [
            ("cpi", 1, name, pd.Timestamp(2024, 1, 1) + pd.DateOffset(months=i), 100.0,
             100.0 + miss * rng.uniform(0.5, 1.5))
            for i in range(n)
            for name, miss in misses.items()
        ],
        columns=["target", "horizon_months", "model_type", "target_date", "y_true", "y_pred"],
    )


def test_models_are_compared_with_the_better_simple_rule() -> None:
    preds = _predictions({"no_change": 2.0, "trend": 1.0, "var": 1.5, "xgboost": 0.5})
    test = score_predictions(preds)[0]
    scores = {s.model_type: s for s in test.scores}
    assert test.best_baseline == "trend"
    assert test.model_won and test.scores[0].model_type == "xgboost"
    assert scores["xgboost"].improvement == pytest.approx(
        1 - scores["xgboost"].average_miss / scores["trend"].average_miss
    )
    assert scores["var"].improvement is not None and scores["var"].improvement < 0
    assert scores["trend"].improvement is None
    assert "significant" in describe_accuracy([test])


def test_no_results_yet() -> None:
    assert score_predictions(_predictions({}, 0)) == []
    assert describe_accuracy([]) == ""


def test_diebold_mariano_known_value() -> None:
    model, base = np.arange(1.0, 13.0), np.full(12, 5.0)
    d = model - 5
    t = d.mean() / np.sqrt(d.var(ddof=1) / 12)  # at one step the correction gives a plain t-test
    from scipy import stats

    assert diebold_mariano(model, base, 1) == pytest.approx(2 * stats.t.sf(abs(t), 11))
    assert diebold_mariano(base, base, 1) is None
    assert diebold_mariano(model[:5], base[:5], 1) is None


async def test_old_results_are_replaced() -> None:
    cur = AsyncMock()
    conn = MagicMock()
    conn.cursor.return_value.__aenter__ = AsyncMock(return_value=cur)
    conn.cursor.return_value.__aexit__ = AsyncMock(return_value=False)
    await backtest.replace_predictions(conn, [])
    assert "DELETE" in cur.execute.await_args.args[0]
    cur.executemany.assert_awaited_once()
