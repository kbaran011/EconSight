from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

from econsight.rag.ingestion import _METHODOLOGY_PATH, parse_sections
from econsight.rag.query_engine import _narrative_answer
from econsight.rag.snapshot import Forecast, Snapshot, live_snapshot
from econsight.report.brief import _build_outlook, _render_brief_html

_CHUNKS = [{"title": "Economic health score", "text": "Average of eight indicators."}]


def _brief(outlook: str) -> str:
    return _render_brief_html("2026-11", 5.2, 0.4, [], [], outlook)


def test_each_methodology_section_is_its_own_chunk() -> None:
    chunks = parse_sections(_METHODOLOGY_PATH.read_text(encoding="utf-8"))
    titles = [c["title"] for c in chunks]
    assert "Economic health score" in titles
    assert len(titles) == len(set(titles)) >= 8
    # all-MiniLM-L6-v2 ignores everything past 256 tokens.
    assert all(50 < len(c["text"]) for c in chunks)


async def test_explanations_receive_methodology_and_live_data() -> None:
    complete = AsyncMock(return_value="ok")
    with (
        patch("econsight.rag.query_engine.retrieve", AsyncMock(return_value=_CHUNKS)),
        patch("econsight.rag.query_engine.db_connection_readonly", MagicMock()) as db,
        patch(
            "econsight.rag.query_engine.live_snapshot",
            AsyncMock(return_value=_snapshot(6.4, 6.6)),
        ),
        patch("econsight.rag.query_engine._complete", complete),
    ):
        db.return_value.__aenter__ = AsyncMock()
        db.return_value.__aexit__ = AsyncMock(return_value=False)
        response = await _narrative_answer("What does the score mean?")
    prompt = complete.await_args.args[1]
    assert "Average of eight indicators." in prompt
    assert "6.40 in November 2026" in prompt
    assert response.sources == ["Economic health score", "database"]


async def test_explanations_survive_a_database_outage() -> None:
    with (
        patch("econsight.rag.query_engine.retrieve", AsyncMock(return_value=_CHUNKS)),
        patch("econsight.rag.query_engine.db_connection_readonly", side_effect=RuntimeError),
        patch("econsight.rag.query_engine._complete", AsyncMock(return_value="ok")),
    ):
        response = await _narrative_answer("What does the score mean?")
    assert response.answer == "ok"
    assert response.sources == ["Economic health score"]


def _snapshot(now: float, before: float) -> Snapshot:
    return Snapshot(
        series={"unemployment_rate": [(date(2025, 11, 1), before), (date(2026, 11, 1), now)]},
        forecasts=[
            Forecast("unemployment_rate", "xgboost", date(2026, 12, 1), 6.44, 6.17, 6.69),
            Forecast("unemployment_rate", "xgboost", date(2027, 2, 1), 6.39, 6.02, 6.68),
            Forecast("unemployment_rate", "var", date(2027, 2, 1), 6.96, None, None),
        ],
    )


async def test_snapshot_skips_gaps_and_states_cpi_forecasts_as_inflation() -> None:
    conn = MagicMock()
    past = [
        ("cpi", 1, m, date(2026, 11, 1), 170.0, p)
        for m, p in (("no_change", 169.0), ("trend", 169.5), ("var", 168.0), ("xgboost", 169.4))
    ]
    results = [
        [(date(2026, 11, 1), None, 6.4, 2.5, 3.4, 0.9, 0.7)],
        [(date(2026, 11, 1), 5.16, {"bond_10yr": -1.37})],
        [("cpi", "xgboost", date(2027, 2, 1), 171.7, 168.3, 173.4, 170.0)],
        past,
    ]
    conn.execute = AsyncMock(
        side_effect=[MagicMock(fetchall=AsyncMock(return_value=r)) for r in results]
    )
    snapshot = await live_snapshot(conn)
    text = snapshot.as_text()
    assert snapshot.series["cpi_yoy"] == []
    assert "Unemployment rate, %: 6.40 in November 2026" in text
    assert "simple rules were more accurate than both models in 1 of 1 comparisons" in text
    assert "CPI inflation, yearly %, for February 2027: 1.00 (range -1.00 to 2.00)" in text


def test_outlook_states_direction_and_furthest_forecast() -> None:
    assert _build_outlook(_snapshot(now=6.4, before=6.6)) == (
        "The unemployment rate was 6.40% in November 2026, down from 6.60% a year earlier. "
        "XGBoost puts it at 6.39% in February 2027, with a P10\u2013P90 range of 6.02% to 6.68%."
    )
    assert "up from 6.20%" in _build_outlook(_snapshot(now=6.4, before=6.2))
    assert "unchanged from a year earlier" in _build_outlook(_snapshot(now=6.4, before=6.4))


def test_outlook_section_is_omitted_without_data() -> None:
    outlook = _build_outlook(Snapshot(series={}, forecasts=[]))
    assert outlook == ""
    assert "Economic Outlook</h2>" not in _brief(outlook)
