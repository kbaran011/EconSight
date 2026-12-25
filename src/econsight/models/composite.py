from __future__ import annotations

from pathlib import Path
from statistics import NormalDist

import joblib
import pandas as pd

INFLATION_TARGET = 2.0  # Bank of Canada midpoint, percent


def health_components(monthly: pd.DataFrame) -> pd.DataFrame:
    """Turn load_monthly() output into readings where higher always means healthier.

    Trending series enter as growth rates, so the score cannot rise or fall just because time
    passes. M2++ is left out because faster money growth is not clearly good or bad.
    """

    def yoy(col: str) -> pd.Series:
        return (monthly[col] / monthly[col].shift(12) - 1) * 100

    return pd.DataFrame(
        {
            "gdp": yoy("gdp"),
            "unemployment_rate": -monthly["unemployment_rate"],
            "cpi": -(yoy("cpi") - INFLATION_TARGET).abs(),
            "ippi": -(yoy("ippi") - INFLATION_TARGET).abs(),
            "overnight_rate": -monthly["overnight_rate"],
            "bond_10yr": -monthly["bond_10yr"],
            "yield_spread": monthly["bond_10yr"] - monthly["overnight_rate"],
            "cadusd": -yoy("cadusd").abs(),
        }
    ).dropna()


class CompositeScorer:
    """Equal-weight 0-10 index; 5 means every indicator sits at its historical average."""

    def __init__(self) -> None:
        self._mean: pd.Series | None = None
        self._std: pd.Series | None = None

    def fit(self, monthly: pd.DataFrame) -> None:
        components = health_components(monthly)
        self._mean = components.mean()
        self._std = components.std(ddof=0).replace(0, 1.0)

    def score(self, monthly: pd.DataFrame) -> pd.DataFrame:
        """component_scores holds each indicator's z-score; negative values pull it down."""
        if self._mean is None or self._std is None:
            raise RuntimeError("Call fit() before score()")
        z = (health_components(monthly) - self._mean) / self._std
        # The normal CDF bounds each indicator, so one extreme month cannot swamp the rest.
        scores = 10 * z.map(NormalDist().cdf).mean(axis=1)
        return pd.DataFrame(
            {"score": scores, "component_scores": z.to_dict(orient="records")}, index=z.index
        )

    def save(self, path: Path) -> None:
        joblib.dump({"mean": self._mean, "std": self._std}, path)

    def load(self, path: Path) -> None:
        data = joblib.load(path)
        self._mean = data["mean"]
        self._std = data["std"]
