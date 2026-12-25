from __future__ import annotations

from datetime import date
from typing import Any, LiteralString, cast

import pandas as pd
import psycopg

_RAW_COLS = [
    "gdp", "cpi", "unemployment_rate", "ippi", "retail_trade",
    "overnight_rate", "cadusd", "bond_10yr", "m2pp",
]

_SQL = """
    SELECT period_date, gdp, cpi, unemployment_rate, ippi, retail_trade,
           overnight_rate, cadusd, bond_10yr, m2pp
    FROM marts.mart_monthly_macro_indicators
    WHERE data_complete = TRUE
    ORDER BY period_date ASC
"""

_MONTHLY_SQL = """
    SELECT period_date, gdp, cpi, unemployment_rate, ippi, retail_trade,
           overnight_rate, cadusd, bond_10yr, m2pp
    FROM marts.mart_monthly_macro_indicators
    ORDER BY period_date ASC
"""

# Months between a value's reference date and the first forecast origin that may use it.
# Quarterly GDP is dated at quarter start and released about two months after quarter end.
_PUBLICATION_LAG = {"gdp": 4, "m2pp": 1}

# StatCan table 20-10-0008 ends in December 2022, so it cannot feed current forecasts.
_DISCONTINUED = ["retail_trade"]


async def _fetch_indicators(conn: psycopg.AsyncConnection[Any], sql: LiteralString) -> pd.DataFrame:
    async with conn.cursor() as cur:
        await cur.execute(sql)
        rows = await cur.fetchall()
        cols = [d[0] for d in cur.description]  # type: ignore[union-attr]
    df = pd.DataFrame(rows, columns=cols)
    df["period_date"] = df["period_date"].apply(
        lambda v: v if isinstance(v, date) else v.date()
    )
    df = df.set_index("period_date").sort_index()
    return cast(pd.DataFrame, df[_RAW_COLS].apply(pd.to_numeric, errors="coerce"))


async def load_mart(conn: psycopg.AsyncConnection[Any]) -> pd.DataFrame:
    """Rows with a GDP release, i.e. one per quarter. Forecasting needs load_monthly()."""
    return await _fetch_indicators(conn, _SQL)


async def load_monthly(conn: psycopg.AsyncConnection[Any]) -> pd.DataFrame:
    """One row per calendar month, holding only values published by that month's origin."""
    return to_monthly_inputs(await _fetch_indicators(conn, _MONTHLY_SQL))


def to_monthly_inputs(raw: pd.DataFrame) -> pd.DataFrame:
    df = raw.drop(columns=_DISCONTINUED)
    # A gap-free calendar, so that shifting by n rows always means n months.
    months = pd.date_range(df.index[0], df.index[-1], freq="MS").date
    df = df.reindex(months)
    for col, lag in _PUBLICATION_LAG.items():
        df[col] = df[col].shift(lag)
    # Quarterly series: carry the latest release until the next one, but no further.
    df["gdp"] = df["gdp"].ffill(limit=2)
    return df


def build_feature_matrix(df: pd.DataFrame) -> pd.DataFrame:
    """Lags, rolling means, differences and YoY changes for every column of df."""
    frames: list[pd.DataFrame] = [df.copy()]

    for col in df.columns:
        s = df[col]
        # Lags
        for lag in [1, 2, 3, 6, 12]:
            frames.append(s.shift(lag).rename(f"{col}_lag{lag}").to_frame())
        # Rolling means (shift(1) avoids look-ahead)
        for window in [3, 6]:
            frames.append(
                s.shift(1).rolling(window).mean().rename(f"{col}_roll{window}").to_frame()
            )
        # First difference
        frames.append(s.diff().rename(f"{col}_diff").to_frame())
        # YoY change
        frames.append(
            ((s - s.shift(12)) / s.shift(12).abs() * 100).rename(f"{col}_yoy").to_frame()
        )

    X = pd.concat(frames, axis=1)
    X = X.dropna()
    return X
