from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
import shap
from sklearn.metrics import mean_absolute_error, mean_squared_error
from xgboost.sklearn import XGBRegressor

TARGETS: list[str] = ["cpi", "unemployment_rate", "overnight_rate"]
HORIZONS: list[int] = [1, 3]

# Spring 2020 moves are many times larger than any others and dominate a squared-error fit.
# Training skips pairs that start or end here; evaluation never skips anything.
COVID_SHOCK = (date(2020, 3, 1), date(2020, 6, 1))


@dataclass
class ModelMetrics:
    target: str
    horizon: int
    train_rmse: float
    test_rmse: float
    train_mae: float
    test_mae: float


def make_estimator() -> XGBRegressor:
    """Canonical XGBoost hyperparameters, shared by training and backtesting."""
    return XGBRegressor(
        n_estimators=200,
        max_depth=4,
        learning_rate=0.05,
        subsample=0.8,
        random_state=42,
        n_jobs=-1,
    )


class XGBForecastModel:
    """Forecasts a target level `horizon` months ahead.

    Trees cannot predict beyond the range they were trained on, so a trending level such as
    CPI is modelled as its change from the current value, which is then added back.
    """

    def __init__(self, target: str, horizon: int) -> None:
        self.target = target
        self.horizon = horizon
        self._model: XGBRegressor | None = None
        # Actual minus predicted, each from a model fitted only on data known at the time.
        self.oos_errors: np.ndarray[Any, Any] = np.array([])

    def _fit_estimator(self, X: pd.DataFrame, y: pd.Series) -> XGBRegressor:
        origin = pd.DatetimeIndex(X.index)
        target_month = origin + pd.DateOffset(months=self.horizon)
        start, end = (pd.Timestamp(d) for d in COVID_SHOCK)
        keep = ~(
            ((origin >= start) & (origin <= end))
            | ((target_month >= start) & (target_month <= end))
        )
        return make_estimator().fit(X[keep], (y - X[self.target])[keep])

    def _predict_levels(self, model: XGBRegressor, X: pd.DataFrame) -> np.ndarray[Any, Any]:
        levels: np.ndarray[Any, Any] = X[self.target].to_numpy(dtype=float) + model.predict(X)
        return levels

    def fit(self, X: pd.DataFrame, y: pd.Series) -> ModelMetrics:
        """X and y must be consecutive months; y holds the target level `horizon` ahead."""
        split = int(len(X) * 0.8)
        # The last training target must already be observed at the first test origin.
        train_end = split - self.horizon + 1
        X_train, X_test = X.iloc[:train_end], X.iloc[split:]
        y_train, y_test = y.iloc[:train_end], y.iloc[split:]

        holdout = self._fit_estimator(X_train, y_train)
        train_pred = self._predict_levels(holdout, X_train)
        test_pred = self._predict_levels(holdout, X_test)

        self.oos_errors = self._walk_forward_errors(X, y)
        self._model = self._fit_estimator(X, y)

        return ModelMetrics(
            target=self.target,
            horizon=self.horizon,
            train_rmse=float(np.sqrt(mean_squared_error(y_train, train_pred))),
            test_rmse=float(np.sqrt(mean_squared_error(y_test, test_pred))),
            train_mae=float(mean_absolute_error(y_train, train_pred)),
            test_mae=float(mean_absolute_error(y_test, test_pred)),
        )

    def _walk_forward_errors(self, X: pd.DataFrame, y: pd.Series) -> np.ndarray[Any, Any]:
        errors: list[float] = []
        for origin in range(max(len(X) // 2, 10), len(X)):
            known = origin - self.horizon + 1
            pred = self.fit_predict(X.iloc[:known], y.iloc[:known], X.iloc[[origin]])
            errors.append(float(y.iloc[origin]) - pred)
        return np.array(errors)

    def fit_predict(self, X: pd.DataFrame, y: pd.Series, x_origin: pd.DataFrame) -> float:
        """One forecast from a throwaway fit, for replaying history."""
        return float(self._predict_levels(self._fit_estimator(X, y), x_origin)[0])

    def predict(self, X: pd.DataFrame) -> float:
        if self._model is None:
            raise RuntimeError("Call fit() before predict()")
        return float(self._predict_levels(self._model, X.iloc[[-1]])[0])

    def shap_values(self, X: pd.DataFrame) -> np.ndarray[Any, Any]:
        if self._model is None:
            raise RuntimeError("Call fit() before shap_values()")
        explainer = shap.TreeExplainer(self._model)
        return np.array(explainer.shap_values(X))

    def save(self, path: Path) -> None:
        joblib.dump(self._model, path)

    def load(self, path: Path) -> None:
        self._model = joblib.load(path)
