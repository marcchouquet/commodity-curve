import datetime as dt

import polars as pl
import pytest

from commodity_curve.storage import (
    CarryAssumptions,
    carry_margin,
    contango_per_month,
    financing_cost,
    monthly_mean,
    months_paying,
    paying_windows,
    sensitivity,
    vlcc_storage_cost,
)


def _prices(rows: list[tuple[dt.date, float, float]]) -> pl.DataFrame:
    """(date, contract 1, contract 4); contracts 2 and 3 interpolated linearly."""
    return pl.DataFrame(
        {
            "date": [r[0] for r in rows],
            "wti_m1": [r[1] for r in rows],
            "wti_m2": [r[1] + (r[2] - r[1]) / 3 for r in rows],
            "wti_m3": [r[1] + 2 * (r[2] - r[1]) / 3 for r in rows],
            "wti_m4": [r[2] for r in rows],
        }
    )


def test_vlcc_storage_cost():
    # 40,000 USD/day * 30 days / 2,000,000 bbl = 0.60 USD/bbl/month
    assert vlcc_storage_cost(40_000) == pytest.approx(0.60)
    assert vlcc_storage_cost(100_000, 2_000_000, 30) == pytest.approx(1.50)
    assert vlcc_storage_cost(50_000, 1_000_000, 30) == pytest.approx(1.50)
    assert CarryAssumptions().vlcc_usd_bbl_month == pytest.approx(0.60)
    with pytest.raises(ValueError):
        vlcc_storage_cost(40_000, 0)


def test_financing_cost_floors_price_at_zero():
    frame = pl.DataFrame({"p": [60.0, -37.63, 0.0]})
    out = frame.select(financing_cost("p", 0.05))["p"].to_list()
    # 60 * 0.05 / 12 = 0.25
    assert out == pytest.approx([0.25, 0.0, 0.0])


def test_contango_per_month():
    frame = pl.DataFrame({"near": [50.0, 53.0], "far": [53.0, 50.0]})
    out = frame.select(contango_per_month("near", "far", 3))["far"].to_list()
    assert out == pytest.approx([1.0, -1.0])
    with pytest.raises(ValueError):
        contango_per_month("near", "far", 0)


def test_carry_margin_three_month_hold():
    prices = _prices([(dt.date(2009, 1, 2), 50.0, 53.0), (dt.date(2009, 1, 5), 60.0, 57.0)])
    out = carry_margin(prices, storage_usd_bbl_month=0.60, financing_rate=0.06, hold_months=3)
    # day 1: contango (53 - 50) / 3 = 1.00 ; carry 0.60 + 50 * 0.06 / 12 = 0.85 ; margin 0.15
    # day 2: contango (57 - 60) / 3 = -1.00 ; carry 0.60 + 60 * 0.06 / 12 = 0.90 ; margin -1.90
    assert out["contango"].to_list() == pytest.approx([1.0, -1.0])
    assert out["carry"].to_list() == pytest.approx([0.85, 0.90])
    assert out["margin"].to_list() == pytest.approx([0.15, -1.90])


def test_carry_margin_one_month_hold_uses_contract_2():
    prices = _prices([(dt.date(2009, 1, 2), 50.0, 53.0)])  # contract 2 = 51
    out = carry_margin(prices, 0.0, 0.0, hold_months=1)
    assert out["contango"].to_list() == pytest.approx([1.0])
    with pytest.raises(ValueError):
        carry_margin(prices, 0.0, 0.0, hold_months=4)


def test_monthly_mean():
    daily = pl.DataFrame(
        {
            "date": [dt.date(2020, 1, 2), dt.date(2020, 1, 31), dt.date(2020, 2, 3)],
            "margin": [1.0, 2.0, 4.0],
        }
    )
    out = monthly_mean(daily, ["margin"])
    assert out["month"].to_list() == [dt.date(2020, 1, 1), dt.date(2020, 2, 1)]
    assert out["margin"].to_list() == pytest.approx([1.5, 4.0])


def _months(start: dt.date, margins: list[float]) -> pl.DataFrame:
    months = pl.date_range(start, start.replace(year=start.year + 2), "1mo", eager=True)
    return pl.DataFrame({"month": months[: len(margins)], "margin": margins})


def test_paying_windows_groups_consecutive_months_across_year_end():
    # Nov 2008 .. Jun 2009; a zero margin does not count as paying
    monthly = _months(dt.date(2008, 11, 1), [0.1, 0.2, 0.3, -0.1, 0.0, 0.4, 0.5, -0.2])
    w = paying_windows(monthly)
    assert w["start"].to_list() == [dt.date(2008, 11, 1), dt.date(2009, 4, 1)]
    assert w["end"].to_list() == [dt.date(2009, 1, 1), dt.date(2009, 5, 1)]
    assert w["months"].to_list() == [3, 2]
    assert w["mean_margin"].to_list() == pytest.approx([0.2, 0.45])
    assert w["peak_margin"].to_list() == pytest.approx([0.3, 0.5])
    assert w["cumulative_margin"].to_list() == pytest.approx([0.6, 0.9])


def test_paying_windows_break_on_missing_month():
    monthly = pl.DataFrame(
        {"month": [dt.date(2020, 3, 1), dt.date(2020, 5, 1)], "margin": [0.1, 0.2]}
    )
    assert paying_windows(monthly)["months"].to_list() == [1, 1]


def test_months_paying_and_sensitivity_grid():
    # January: contango (53 - 50) / 3 = 1.0 a month; February: (50.6 - 50) / 3 = 0.2 a month
    prices = _prices([(dt.date(2016, 1, 4), 50.0, 53.0), (dt.date(2016, 2, 1), 50.0, 50.6)])
    # financing at 6% on 50 USD = 0.25 a month
    assert months_paying(prices, 0.10, 0.00) == 2  # margins 0.90, 0.10
    assert months_paying(prices, 0.10, 0.06) == 1  # margins 0.65, -0.15
    assert months_paying(prices, 0.50, 0.00) == 1  # margins 0.50, -0.30
    assert months_paying(prices, 0.50, 0.06) == 1  # margins 0.25, -0.55
    assert months_paying(prices, 1.50, 0.00) == 0
    grid = sensitivity(prices, [0.10, 0.50], [0.00, 0.06])
    assert grid["months_paying"].to_list() == [2, 1, 1, 1]
    assert grid["storage_usd_bbl_month"].to_list() == [0.10, 0.10, 0.50, 0.50]
    assert grid["financing_rate"].to_list() == [0.00, 0.06, 0.00, 0.06]
