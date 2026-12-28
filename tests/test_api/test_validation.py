from datetime import date
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

ROWS = [
    ("unemployment_rate", 3, name, date(2026, 11, 1), 6.4, predicted)
    for name, predicted in (
        ("no_change", 6.6), ("trend", 6.9), ("var", 7.2), ("xgboost", 6.5),
    )
]


@pytest.mark.parametrize("rows", [ROWS, []])
async def test_get_validation(rows: list[tuple[object, ...]]) -> None:
    from econsight.api.dependencies import get_db_readonly
    from econsight.api.main import app

    conn = MagicMock()
    conn.execute = AsyncMock(return_value=MagicMock(fetchall=AsyncMock(return_value=rows)))

    async def override_db():
        yield conn

    app.dependency_overrides[get_db_readonly] = override_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r = await client.get("/api/validation")
    app.dependency_overrides.clear()

    assert r.status_code == 200
    if not rows:
        assert r.json() == []
        return
    [result] = r.json()
    assert result["best_baseline"] == "no_change"
    assert [s["model_type"] for s in result["scores"]] == ["xgboost", "no_change", "trend", "var"]
    assert result["history"] == [
        {"month": "2026-11-01", "actual": 6.4,
         "no_change": 6.6, "trend": 6.9, "var": 7.2, "xgboost": 6.5}
    ]
