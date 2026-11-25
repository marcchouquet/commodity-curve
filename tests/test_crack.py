import datetime as dt

import polars as pl
import pytest

from commodity_curve.crack import GALLONS_PER_BARREL, crack_321, crack_series, usd_gal_to_usd_bbl


def test_gallon_to_barrel_conversion():
    frame = pl.DataFrame({"p": [2.5, 1.0]})
    assert GALLONS_PER_BARREL == 42.0
    assert frame.select(usd_gal_to_usd_bbl("p"))["p"].to_list() == pytest.approx([105.0, 42.0])


def test_crack_321_round_numbers():
    # gasoline 2.50 * 42 = 105 ; distillate 3.00 * 42 = 126
    # (2 * 105 + 126 - 3 * 80) / 3 = 96 / 3 = 32
    frame = pl.DataFrame({"g": [2.50], "d": [3.00], "c": [80.0]})
    assert frame.select(crack_321("g", "d", "c").alias("x"))["x"].to_list() == pytest.approx([32.0])


def test_crack_321_on_last_eia_futures_day():
    # 5 April 2024 settlements: RBOB 2.789, ULSD 2.773 USD/gal, WTI 86.91 USD/bbl
    # (2 * 117.138 + 116.466 - 260.73) / 3 = 90.012 / 3 = 30.004
    frame = pl.DataFrame({"g": [2.789], "d": [2.773], "c": [86.91]})
    assert frame.select(crack_321("g", "d", "c").alias("x"))["x"][0] == pytest.approx(30.004)


def test_crack_series_skips_incomplete_days():
    prices = pl.DataFrame(
        {
            "date": [dt.date(2024, 1, 2), dt.date(2024, 1, 3)],
            "rbob_m1": [2.50, None],
            "ulsd_m1": [3.00, 3.00],
            "wti_m1": [80.0, 80.0],
        }
    )
    out = crack_series(prices)
    assert out["date"].to_list() == [dt.date(2024, 1, 2)]
    assert out["crack_321"].to_list() == pytest.approx([32.0])
