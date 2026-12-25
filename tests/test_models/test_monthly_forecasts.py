"""Regression tests: forecasts once came from quarterly rows, ended in 2022 and mixed units."""
from datetime import date
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pandas as pd
import pytest

from econsight.models.features import build_feature_matrix, to_monthly_inputs
from econsight.models.forecaster import _add_months, upsert_forecasts
from econsight.models.monte_carlo import SimulationResult, simulate
from econsight.models.var_model import VARModel
from econsight.models.xgb_model import HORIZONS, TARGETS, XGBForecastModel


def raw_mart(n: int = 72) -> pd.DataFrame:
    """Shaped like the real mart: quarterly GDP, dead retail series, late M2, trending CPI."""
    rng = np.random.default_rng(0)
    idx = [_add_months(date(2019, 1, 1), i) for i in range(n)]
    df = pd.DataFrame(
        {
            "gdp": 2_000_000 + 1000.0 * np.arange(n),
            "cpi": 130 + 0.4 * np.arange(n) + rng.normal(0, 0.1, n),
            "unemployment_rate": 6 + np.cumsum(rng.normal(0, 0.1, n)),
            "ippi": 100 + np.cumsum(rng.normal(0, 0.5, n)),
            "retail_trade": 50_000.0,
            "overnight_rate": 2 + np.cumsum(rng.normal(0, 0.05, n)),
            "cadusd": 0.75 + rng.normal(0, 0.01, n),
            "bond_10yr": 2 + np.cumsum(rng.normal(0, 0.05, n)),
            "m2pp": 2_000_000 + 5000.0 * np.arange(n),
        },
        index=idx,
    )
    df.loc[[d for d in idx if d.month % 3 != 1], "gdp"] = np.nan
    df.loc[[d for d in idx if d > date(2022, 12, 1)], "retail_trade"] = np.nan
    df.loc[idx[-1], "m2pp"] = np.nan
    return df


def fit_xgb(levels: pd.DataFrame, target: str, h: int) -> tuple[XGBForecastModel, pd.DataFrame]:
    X = build_feature_matrix(levels)
    y = levels[target].shift(-h).dropna()
    common = X.index.intersection(y.index)
    model = XGBForecastModel(target, h)
    model.fit(X.loc[common], y.loc[common])
    return model, X


def test_inputs_are_monthly_and_reach_the_latest_month() -> None:
    raw = raw_mart()
    X = build_feature_matrix(to_monthly_inputs(raw))
    assert X.index[-1] == raw.index[-1]
    assert all(_add_months(a, 1) == b for a, b in zip(X.index, X.index[1:], strict=False))


def test_missing_month_becomes_a_gap_not_a_shorter_lag() -> None:
    raw = raw_mart()
    monthly = to_monthly_inputs(raw.drop(index=date(2021, 5, 1)))
    assert date(2021, 5, 1) in monthly.index
    assert monthly["cpi"].isna().sum() == 1


def test_gdp_is_only_used_after_publication() -> None:
    raw = raw_mart()
    gdp = to_monthly_inputs(raw)["gdp"]
    q1 = raw.loc[date(2021, 1, 1), "gdp"]
    assert gdp[date(2021, 4, 1)] < q1
    assert list(gdp[date(2021, 5, 1):date(2021, 7, 1)]) == [q1] * 3
    assert gdp[date(2021, 8, 1)] > q1


def test_gdp_is_not_carried_forward_forever() -> None:
    raw = raw_mart()
    raw.loc[raw.index > date(2023, 1, 1), "gdp"] = np.nan
    assert np.isnan(to_monthly_inputs(raw)["gdp"].iloc[-1])


def test_xgboost_can_forecast_above_its_training_range() -> None:
    levels = to_monthly_inputs(raw_mart())
    model, X = fit_xgb(levels, "cpi", 3)
    assert model.predict(X) > levels["cpi"].max()


@pytest.mark.parametrize("horizon", HORIZONS)
def test_errors_never_use_targets_after_the_origin(
    horizon: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    levels = to_monthly_inputs(raw_mart())
    X = build_feature_matrix(levels)
    y = levels["cpi"].shift(-horizon).dropna()
    X = X.loc[X.index.intersection(y.index)]
    y = y.loc[X.index]
    model = XGBForecastModel("cpi", horizon)
    events: list[date] = []
    fit, predict = model._fit_estimator, model._predict_levels

    def spy_fit(X_: pd.DataFrame, y_: pd.Series):  # type: ignore[no-untyped-def]
        events.append(_add_months(X_.index[-1], horizon))
        return fit(X_, y_)

    def spy_predict(m, X_: pd.DataFrame):  # type: ignore[no-untyped-def]
        assert events[-1] == X_.index[0], "newest training target must be dated at the origin"
        return predict(m, X_)

    monkeypatch.setattr(model, "_fit_estimator", spy_fit)
    monkeypatch.setattr(model, "_predict_levels", spy_predict)
    assert len(model._walk_forward_errors(X, y)) == len(X) - max(len(X) // 2, 10)


def test_bands_follow_out_of_sample_errors() -> None:
    levels = to_monthly_inputs(raw_mart())
    models = {}
    for t in TARGETS:
        for h in HORIZONS:
            models[(t, h)], X = fit_xgb(levels, t, h)
            models[(t, h)].oos_errors = np.array([-1.0, 0.0, 1.0])
    band = simulate(models, X).bands[("cpi", 1)]
    point = models[("cpi", 1)].predict(X)
    assert band["p10"] == pytest.approx(point - 1)
    assert band["p90"] == pytest.approx(point + 1)


def test_var_forecasts_are_levels() -> None:
    levels = to_monthly_inputs(raw_mart())
    var = VARModel()
    var.fit(levels)
    last = {t: float(levels[t].iloc[-1]) for t in TARGETS}
    for forecast in var.predict_levels(last, HORIZONS).values():
        assert forecast["cpi"] == pytest.approx(last["cpi"], rel=0.05)


def test_differenced_var_changes_are_accumulated() -> None:
    var = VARModel()
    var._model_type = "var"
    var._fitted_model = MagicMock(k_ar=1, endog=np.zeros((5, 3)))
    var._fitted_model.forecast.return_value = np.array([[1.0, 0.1, 0.0]] * 3)
    last = {"cpi": 160.0, "unemployment_rate": 6.0, "overnight_rate": 2.0}
    out = var.predict_levels(last, [1, 3])
    assert out[1]["cpi"] == pytest.approx(161)
    assert out[3]["cpi"] == pytest.approx(163)
    assert out[3]["unemployment_rate"] == pytest.approx(6.3)


def test_add_months_crosses_year_end() -> None:
    assert _add_months(date(2025, 11, 1), 1) == date(2025, 12, 1)
    assert _add_months(date(2025, 11, 1), 3) == date(2026, 2, 1)


async def test_each_horizon_is_stored_under_the_month_it_predicts() -> None:
    cur = AsyncMock()
    conn = MagicMock()
    conn.cursor.return_value.__aenter__ = AsyncMock(return_value=cur)
    conn.cursor.return_value.__aexit__ = AsyncMock(return_value=False)
    X = pd.DataFrame({"cpi": [1.0]}, index=[date(2026, 4, 1)])
    band = {"p10": 1.0, "p50": 2.0, "p90": 3.0}
    sim = SimulationResult(bands={(t, h): band for t in TARGETS for h in HORIZONS}, scenarios={})
    models = {(t, h): MagicMock(predict=lambda _: 2.0) for t in TARGETS for h in HORIZONS}
    levels = {h: {t: 2.0 for t in TARGETS} for h in HORIZONS}
    await upsert_forecasts(conn, levels, models, X, sim)  # type: ignore[arg-type]
    rows = cur.executemany.await_args.args[1]
    assert {(r[2], r[0]) for r in rows} == {(1, date(2026, 5, 1)), (3, date(2026, 7, 1))}


def test_covid_shock_is_left_out_of_training(monkeypatch: pytest.MonkeyPatch) -> None:
    months = [_add_months(date(2020, 1, 1), i) for i in range(9)]
    X = pd.DataFrame({"cpi": np.arange(9.0)}, index=months)
    fitted = MagicMock()
    monkeypatch.setattr("econsight.models.xgb_model.make_estimator", lambda: fitted)
    XGBForecastModel("cpi", 1)._fit_estimator(X, X["cpi"] + 1)
    # Feb is dropped because its one-month-ahead target falls in March.
    assert list(fitted.fit.call_args.args[0].index) == [months[0], *months[6:]]
