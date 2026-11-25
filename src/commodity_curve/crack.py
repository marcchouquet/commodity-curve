"""Refining margin: the 3-2-1 crack spread.

Three barrels of crude yield roughly two barrels of gasoline and one of distillate. The
3-2-1 crack is the value of that product slate minus the crude, per barrel of crude:

    (2 * gasoline + 1 * distillate - 3 * crude) / 3     (all in USD/bbl)

NYMEX product futures are quoted in USD per US gallon; one barrel is 42 gallons.
"""

from __future__ import annotations

import polars as pl

from commodity_curve.curve import col

GALLONS_PER_BARREL = 42.0


def usd_gal_to_usd_bbl(price: str | pl.Expr) -> pl.Expr:
    return col(price) * GALLONS_PER_BARREL


def crack_321(
    gasoline_usd_gal: str | pl.Expr,
    distillate_usd_gal: str | pl.Expr,
    crude_usd_bbl: str | pl.Expr,
) -> pl.Expr:
    """3-2-1 crack spread in USD per barrel of crude."""
    gasoline = usd_gal_to_usd_bbl(gasoline_usd_gal)
    distillate = usd_gal_to_usd_bbl(distillate_usd_gal)
    return (2 * gasoline + distillate - 3 * col(crude_usd_bbl)) / 3


def crack_series(prices: pl.DataFrame) -> pl.DataFrame:
    """Daily front-month 3-2-1 crack from RBOB, NY Harbor ULSD and WTI contract 1."""
    needed = ("rbob_m1", "ulsd_m1", "wti_m1")
    return prices.filter(pl.all_horizontal(pl.col(c).is_not_null() for c in needed)).select(
        "date", crack_321("rbob_m1", "ulsd_m1", "wti_m1").alias("crack_321")
    )
