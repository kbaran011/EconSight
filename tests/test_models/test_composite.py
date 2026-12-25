from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from econsight.models.composite import CompositeScorer, health_components

_KEYS = {
    "gdp", "cpi", "unemployment_rate", "ippi", "overnight_rate", "cadusd", "bond_10yr",
    "yield_spread",
}


def make_monthly(n: int = 96) -> pd.DataFrame:
    """Shaped like load_monthly(): prices and GDP trend upwards, the rest wander."""
    rng = np.random.default_rng(42)
    t = np.arange(n)
    return pd.DataFrame(
        {
            "gdp": 2_000_000 * 1.0015**t * (1 + rng.normal(0, 0.002, n)),
            "cpi": 130 * 1.0017**t * (1 + rng.normal(0, 0.002, n)),
            "unemployment_rate": 6 + rng.normal(0, 0.5, n),
            "ippi": 100 * 1.0017**t * (1 + rng.normal(0, 0.005, n)),
            "overnight_rate": 2 + rng.normal(0, 0.5, n),
            "cadusd": 0.75 + rng.normal(0, 0.02, n),
            "bond_10yr": 2.5 + rng.normal(0, 0.3, n),
            "m2pp": 2_000_000 * 1.004**t,
        },
        index=[date(2015 + i // 12, i % 12 + 1, 1) for i in range(n)],
    )


def scored(df: pd.DataFrame) -> pd.DataFrame:
    scorer = CompositeScorer()
    scorer.fit(df)
    return scorer.score(df)


def test_scores_are_on_a_0_to_10_scale_centred_on_5() -> None:
    result = scored(make_monthly())
    assert result["score"].between(0, 10).all()
    assert result["score"].mean() == pytest.approx(5, abs=0.5)


def test_every_month_after_the_first_year_is_scored() -> None:
    df = make_monthly()
    assert list(scored(df).index) == list(df.index[12:])


def test_component_keys() -> None:
    assert all(set(c) == _KEYS for c in scored(make_monthly())["component_scores"])


@pytest.mark.parametrize(
    ("column", "worse"),
    [
        ("gdp", 0.95),
        ("cpi", 1.10),
        ("ippi", 1.15),
        ("unemployment_rate", 1.5),
        ("overnight_rate", 2.0),
        ("cadusd", 0.8),
    ],
)
def test_worse_conditions_lower_the_score(column: str, worse: float) -> None:
    df = make_monthly()
    scorer = CompositeScorer()
    scorer.fit(df)
    before = scorer.score(df)["score"].iloc[-1]
    df.iloc[-1, df.columns.get_loc(column)] *= worse
    assert scorer.score(df)["score"].iloc[-1] < before


def test_new_months_do_not_flip_the_history() -> None:
    """The PCA version came out mirror-imaged when six months of data were added."""
    df = make_monthly()
    old, new = scored(df.iloc[:-6])["score"], scored(df)["score"]
    assert old.corr(new.loc[old.index]) > 0.99
    assert (old - new.loc[old.index]).abs().max() < 0.5


def test_score_does_not_follow_the_calendar() -> None:
    score = scored(make_monthly())["score"]
    assert abs(np.corrcoef(score, np.arange(len(score)))[0, 1]) < 0.4


def test_inflation_is_judged_by_distance_from_target() -> None:
    df = make_monthly(14)
    df["cpi"] = 100.0
    df.iloc[12, df.columns.get_loc("cpi")] = 102.0
    df.iloc[13, df.columns.get_loc("cpi")] = 98.0
    assert list(health_components(df)["cpi"]) == pytest.approx([0.0, -4.0])


def test_raises_if_score_before_fit() -> None:
    with pytest.raises(RuntimeError, match="fit"):
        CompositeScorer().score(make_monthly())


def test_save_load_roundtrip(tmp_path: Path) -> None:
    df = make_monthly()
    scorer = CompositeScorer()
    scorer.fit(df)
    scorer.save(tmp_path / "scorer.pkl")
    loaded = CompositeScorer()
    loaded.load(tmp_path / "scorer.pkl")
    pd.testing.assert_series_equal(scorer.score(df)["score"], loaded.score(df)["score"])
