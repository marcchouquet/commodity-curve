import datetime as dt

import polars as pl
import pytest

from commodity_curve.curve import (
    annualised_spread,
    regime,
    regime_shares,
    roll_yield,
    spread,
    term_structure,
)


def _eval(frame: pl.DataFrame, expr: pl.Expr) -> list:
    return frame.select(expr.alias("out"))["out"].to_list()


def test_spread_is_near_minus_far():
    frame = pl.DataFrame({"m1": [80.0, 70.0], "m2": [79.0, 71.5]})
    assert _eval(frame, spread("m1", "m2")) == pytest.approx([1.0, -1.5])


def test_annualised_spread_one_and_three_months():
    frame = pl.DataFrame({"m1": [80.0, 70.0], "m2": [79.0, 71.5], "m4": [77.0, 70.0]})
    # (80 - 79) / 80 * 12 = 0.15 ; (70 - 71.5) / 70 * 12 = -18 / 70
    assert _eval(frame, annualised_spread("m1", "m2", 1)) == pytest.approx([0.15, -18 / 70])
    # (80 - 77) / 80 * 12 / 3 = 0.15 ; flat curve gives 0
    assert _eval(frame, annualised_spread("m1", "m4", 3)) == pytest.approx([0.15, 0.0])


def test_annualised_spread_is_null_for_non_positive_front():
    frame = pl.DataFrame({"m1": [-37.63, 0.0], "m2": [20.43, 1.0]})
    assert _eval(frame, annualised_spread("m1", "m2", 1)) == [None, None]


def test_annualised_spread_rejects_bad_tenor():
    with pytest.raises(ValueError):
        annualised_spread("m1", "m2", 0)


def test_roll_yield_log_annualised():
    frame = pl.DataFrame({"m1": [100.0, 99.0, -1.0], "m2": [99.0, 100.0, 20.0]})
    # ln(100 / 99) = 0.0100503359 ; x 12 = 0.1206040302
    out = _eval(frame, roll_yield("m1", "m2"))
    assert out[0] == pytest.approx(0.1206040302, rel=1e-9)
    assert out[1] == pytest.approx(-0.1206040302, rel=1e-9)
    assert out[2] is None


def test_regime_classification_with_flat_band():
    frame = pl.DataFrame({"s": [0.5, -0.5, 0.05, -0.10, None]})
    assert _eval(frame, regime("s", flat_band=0.10)) == [
        "backwardation",
        "contango",
        "flat",
        "flat",  # -0.10 is on the band edge, not below it
        None,
    ]


def test_regime_rejects_negative_band():
    with pytest.raises(ValueError):
        regime("s", flat_band=-1.0)


def test_term_structure_drops_incomplete_days_and_computes_columns():
    prices = pl.DataFrame(
        {
            "date": [dt.date(2024, 1, 2), dt.date(2024, 1, 3), dt.date(2024, 1, 4)],
            "wti_m1": [80.0, 60.0, 70.0],
            "wti_m2": [79.0, 61.0, 70.0],
            "wti_m3": [78.0, None, 70.0],
            "wti_m4": [77.0, 63.0, 70.0],
        }
    )
    ts = term_structure(prices)
    assert ts["date"].to_list() == [dt.date(2024, 1, 2), dt.date(2024, 1, 4)]
    row = ts.row(0, named=True)
    assert row["m1_m2"] == pytest.approx(1.0)
    assert row["m1_m4"] == pytest.approx(3.0)
    assert row["m1_m2_ann"] == pytest.approx(0.15)
    assert row["m1_m4_ann"] == pytest.approx(0.15)
    assert row["regime"] == "backwardation"
    assert ts.row(1, named=True)["regime"] == "flat"


def test_regime_shares():
    ts = pl.DataFrame({"regime": ["backwardation", "backwardation", "contango", "flat"]})
    assert regime_shares(ts) == {"backwardation": 0.5, "contango": 0.25, "flat": 0.25}
