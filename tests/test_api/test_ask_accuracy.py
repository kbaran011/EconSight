from datetime import date
from decimal import Decimal

from econsight.rag.evaluate import Case, problems
from econsight.rag.query_engine import _format_rows
from econsight.rag.snapshot import Snapshot


def _months(*values: float) -> list[tuple[date, float]]:
    return [(date(2026, i, 1), v) for i, v in enumerate(values, start=1)]


def test_facts_name_the_right_peak_low_and_direction() -> None:
    text = Snapshot({"cpi_yoy": _months(2.0, 3.23, 3.09, 3.09, 2.36)}, []).as_text()
    assert "2.36 in May 2026; down from 3.09 the month before" in text
    assert "the highest was 3.23 (February 2026)" in text
    assert "the lowest was 2.00 (January 2026)" in text


def test_facts_state_what_the_spread_did_when_the_rate_changed() -> None:
    text = Snapshot(
        {"overnight_rate": _months(2.25, 2.5, 2.5), "yield_spread": _months(2.0, 1.61, 1.42)}, []
    ).as_text()
    assert "rose from 2.25% to 2.50% in February 2026" in text
    assert "the yield spread narrowed from 2.00 to 1.61" in text


def test_facts_name_what_drags_the_score_down() -> None:
    text = Snapshot({}, [], {"bond_10yr": -1.37, "gdp": -0.1, "cpi": 0.65}).as_text()
    assert "pulling it down most: the 10-year bond yield (-1.37), GDP growth (-0.10)" in text
    assert "pushing it up most: consumer inflation (CPI) (+0.65)" in text


def test_single_row_reads_as_labelled_values() -> None:
    row = (date(2024, 1, 1), Decimal("158.3"))
    assert _format_rows(["period_date", "cpi"], [row]) == (
        "Month: January 2024\nCPI (2002 = 100): 158.3"
    )


def test_numbers_are_rounded_to_a_readable_length() -> None:
    row = (170.073191094399, 2547648, 0.7005, None)
    text = _format_rows(["point_forecast", "gdp", "cadusd", "p10"], [row])
    assert [line.split(": ")[1] for line in text.split("\n")] == [
        "170.07", "2,547,648", "0.7005", "no data",
    ]


def test_scoring_accepts_right_answers_and_rejects_wrong_ones() -> None:
    case = Case("q", "", never="XGBoost")
    expected = (Decimal("2.36"), date(2026, 11, 1), "narrow")
    good = "The spread narrowed; inflation was 2.4\u202f% in November 2026, after a 3.23% peak."
    assert problems(case, good, expected, None) == []
    assert problems(case, good.replace("2.4", "2.5"), expected, None) == ["missing 2.36"]
    assert problems(case, good.replace("narrowed", "widened"), expected, None)
    assert problems(case, good + " XGBoost", expected, None)
    assert problems(case, "It peaked at 3.09%.", (), 3.23) == [
        "peak given as 3.09, not 3.23"
    ]
