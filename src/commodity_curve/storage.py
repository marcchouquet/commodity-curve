"""Cash-and-carry storage economics.

A storage trade buys prompt barrels, stores them and sells a later futures contract.
It pays when the contango per month exceeds the full cost of carry:

    carry per month = storage cost per bbl per month + financing rate * price / 12

Two storage cases are modelled:

* onshore tank storage, priced directly in USD/bbl/month;
* floating storage on a VLCC, priced from a time-charter rate in USD/day:
  rate * days_per_month / cargo_bbl.

Neither tank nor freight rates are published as free data, so they are explicit
parameters. The defaults in :class:`CarryAssumptions` are round, mid-cycle figures, not
observed rates; the sensitivity table shows how the results move with them.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import polars as pl

from commodity_curve.curve import MONTHS_PER_YEAR, col

VLCC_CARGO_BBL = 2_000_000.0
DAYS_PER_MONTH = 30.0


@dataclass(frozen=True)
class CarryAssumptions:
    """Storage and financing inputs. All are assumptions, none comes from EIA."""

    tank_usd_bbl_month: float = 0.50
    vlcc_tc_usd_day: float = 40_000.0
    vlcc_cargo_bbl: float = VLCC_CARGO_BBL
    days_per_month: float = DAYS_PER_MONTH
    financing_rate: float = 0.05
    hold_months: int = 3

    @property
    def vlcc_usd_bbl_month(self) -> float:
        return vlcc_storage_cost(self.vlcc_tc_usd_day, self.vlcc_cargo_bbl, self.days_per_month)


def vlcc_storage_cost(
    tc_usd_day: float,
    cargo_bbl: float = VLCC_CARGO_BBL,
    days_per_month: float = DAYS_PER_MONTH,
) -> float:
    """Time-charter cost of floating storage in USD/bbl/month."""
    if cargo_bbl <= 0 or days_per_month <= 0:
        raise ValueError("cargo_bbl and days_per_month must be positive")
    return tc_usd_day * days_per_month / cargo_bbl


def financing_cost(price: str | pl.Expr, annual_rate: float) -> pl.Expr:
    """Monthly cost of funding one barrel: rate * price / 12, with the price floored at 0.

    A negative price means the holder is paid to take the barrel, so no capital is tied
    up; the floor stops that from showing up as negative financing.
    """
    return col(price).clip(lower_bound=0.0) * annual_rate / MONTHS_PER_YEAR


def contango_per_month(near: str | pl.Expr, far: str | pl.Expr, months_apart: int) -> pl.Expr:
    """Average monthly contango between two contracts: (far - near) / months_apart."""
    if months_apart <= 0:
        raise ValueError("months_apart must be positive")
    return (col(far) - col(near)) / months_apart


def carry_margin(
    prices: pl.DataFrame,
    storage_usd_bbl_month: float,
    financing_rate: float,
    hold_months: int = 3,
) -> pl.DataFrame:
    """Daily storage margin in USD/bbl/month for a hold of ``hold_months`` months.

    Buys contract 1 and sells contract 1 + hold_months (contracts 2 to 4 are available,
    so hold_months is 1, 2 or 3). Financing is charged on the contract 1 price.
    """
    if hold_months not in (1, 2, 3):
        raise ValueError("hold_months must be 1, 2 or 3 (EIA publishes contracts 1 to 4)")
    far = f"wti_m{1 + hold_months}"
    return (
        prices.filter(pl.col("wti_m1").is_not_null() & pl.col(far).is_not_null())
        .select(
            "date",
            contango_per_month("wti_m1", far, hold_months).alias("contango"),
            (storage_usd_bbl_month + financing_cost("wti_m1", financing_rate)).alias("carry"),
        )
        .with_columns((pl.col("contango") - pl.col("carry")).alias("margin"))
    )


def monthly_mean(daily: pl.DataFrame, columns: Sequence[str]) -> pl.DataFrame:
    """Calendar-month averages of daily columns; ``month`` is the first day of the month."""
    return (
        daily.group_by(pl.col("date").dt.truncate("1mo").alias("month"))
        .agg(pl.col(c).mean() for c in columns)
        .sort("month")
    )


def paying_windows(monthly: pl.DataFrame, margin: str = "margin") -> pl.DataFrame:
    """Group consecutive calendar months with a positive average margin into windows.

    Returns one row per window: first and last month, number of months, mean, peak and
    cumulative margin. Cumulative margin (sum of monthly margins, USD/bbl) is a ranking
    measure, roughly what one barrel kept in storage through the window would have
    earned if rolled monthly; it is not a trade P&L.
    """
    months = monthly.filter(pl.col(margin) > 0).sort("month")
    month_index = pl.col("month").dt.year() * 12 + pl.col("month").dt.month()
    return (
        months.with_row_index("row")
        .with_columns((month_index - pl.col("row")).alias("island"))
        .group_by("island")
        .agg(
            pl.col("month").min().alias("start"),
            pl.col("month").max().alias("end"),
            pl.len().alias("months"),
            pl.col(margin).mean().alias("mean_margin"),
            pl.col(margin).max().alias("peak_margin"),
            pl.col(margin).sum().alias("cumulative_margin"),
        )
        .sort("start")
        .drop("island")
    )


def paying_months(
    prices: pl.DataFrame,
    storage_usd_bbl_month: float,
    financing_rate: float,
    hold_months: int = 3,
) -> pl.DataFrame:
    """Calendar months (month, margin) in which the average storage margin was positive."""
    daily = carry_margin(prices, storage_usd_bbl_month, financing_rate, hold_months)
    return monthly_mean(daily, ["margin"]).filter(pl.col("margin") > 0)


def months_paying(
    prices: pl.DataFrame,
    storage_usd_bbl_month: float,
    financing_rate: float,
    hold_months: int = 3,
) -> int:
    """Number of calendar months in which the average storage margin was positive."""
    return paying_months(prices, storage_usd_bbl_month, financing_rate, hold_months).height


def sensitivity(
    prices: pl.DataFrame,
    storage_costs: Sequence[float],
    financing_rates: Sequence[float],
    hold_months: int = 3,
) -> pl.DataFrame:
    """Months paying for every (storage cost, financing rate) pair, in long format."""
    rows = [
        {
            "storage_usd_bbl_month": cost,
            "financing_rate": rate,
            "months_paying": months_paying(prices, cost, rate, hold_months),
        }
        for cost in storage_costs
        for rate in financing_rates
    ]
    return pl.DataFrame(rows)
