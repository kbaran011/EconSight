from datetime import date

import psycopg
from httpx import ASGITransport, AsyncClient

from econsight.config import settings

_INSERT = """
    INSERT INTO marts.model_forecasts
        (period_date, target, horizon_months, model_type, point_forecast)
    VALUES (%s, 'test_target', 1, 'var', %s)
"""


async def test_api_returns_only_the_latest_forecast() -> None:
    from econsight.api.main import app

    async with await psycopg.AsyncConnection.connect(settings.db_url, autocommit=True) as conn:
        try:
            await conn.execute(_INSERT, (date(1990, 1, 1), 1.0))
            await conn.execute(_INSERT, (date(1990, 2, 1), 2.0))
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                body = (await client.get("/api/forecasts")).json()
        finally:
            await conn.execute("DELETE FROM marts.model_forecasts WHERE target = 'test_target'")

    rows = [r for r in body if r["target"] == "test_target"]
    assert [(r["period_date"], r["point_forecast"]) for r in rows] == [("1990-02-01", 2.0)]
