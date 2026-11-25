"""Term structure of the WTI futures curve.

Sign convention used throughout: a spread is the nearer contract minus the further one,
so a positive spread is backwardation (prompt barrels are dearer) and a negative spread
is contango. EIA contracts 1 to 4 are consecutive delivery months, so contract n is
n - 1 months after contract 1.
"""

from __future__ import annotations

import polars as pl

MONTHS_PER_YEAR = 12
WTI_CONTRACTS = ("wti_m1", "wti_m2", "wti_m3", "wti_m4")
DEFAULT_FLAT_BAND = 0.10  # USD/bbl: |M1 - M4| inside this band is classed as flat

BACKWARDATION = "backwardation"
CONTANGO = "contango"
FLAT = "flat"


def col(x: str | pl.Expr) -> pl.Expr:
    return pl.col(x) if isinstance(x, str) else x


def spread(near: str | pl.Expr, far: str | pl.Expr) -> pl.Expr:
    """Near minus far price, in the contracts' own unit (USD/bbl for WTI)."""
    return col(near) - col(far)


def annualised_spread(near: str | pl.Expr, far: str | pl.Expr, months_apart: int) -> pl.Expr:
    """Spread as a fraction of the near price, scaled to one year.

    (near - far) / near * 12 / months_apart. Undefined (null) when near <= 0, as on
    20 April 2020 when contract 1 settled at -37.63 USD/bbl.
    """
    if months_apart <= 0:
        raise ValueError("months_apart must be positive")
    n, f = col(near), col(far)
    scaled = (n - f) / n * (MONTHS_PER_YEAR / months_apart)
    return pl.when(n > 0).then(scaled).otherwise(None)


def roll_yield(m1: str | pl.Expr, m2: str | pl.Expr) -> pl.Expr:
    """Annualised roll yield of a long front-month position: ln(M1 / M2) * 12.

    Positive in backwardation: the long buys the second contract below the front and,
    if the curve shape holds, it rolls up towards the front price as it nears expiry.
    Null when either price is not positive.
    """
    a, b = col(m1), col(m2)
    ratio = pl.when((a > 0) & (b > 0)).then(a / b).otherwise(None)
    return ratio.log() * MONTHS_PER_YEAR


def regime(spread_expr: str | pl.Expr, flat_band: float = DEFAULT_FLAT_BAND) -> pl.Expr:
    """Classify a near-minus-far spread as backwardation, contango or flat."""
    if flat_band < 0:
        raise ValueError("flat_band must be non-negative")
    s = col(spread_expr)
    return (
        pl.when(s > flat_band)
        .then(pl.lit(BACKWARDATION))
        .when(s < -flat_band)
        .then(pl.lit(CONTANGO))
        .when(s.is_not_null())
        .then(pl.lit(FLAT))
        .otherwise(None)
    )


def term_structure(prices: pl.DataFrame, flat_band: float = DEFAULT_FLAT_BAND) -> pl.DataFrame:
    """Daily spreads, roll yield and regime for days where contracts 1 to 4 all trade."""
    return (
        prices.filter(pl.all_horizontal(pl.col(c).is_not_null() for c in WTI_CONTRACTS))
        .select(
            "date",
            *WTI_CONTRACTS,
            spread("wti_m1", "wti_m2").alias("m1_m2"),
            spread("wti_m1", "wti_m4").alias("m1_m4"),
            annualised_spread("wti_m1", "wti_m2", 1).alias("m1_m2_ann"),
            annualised_spread("wti_m1", "wti_m4", 3).alias("m1_m4_ann"),
            roll_yield("wti_m1", "wti_m2").alias("roll_yield"),
        )
        .with_columns(regime("m1_m4", flat_band).alias("regime"))
    )


def regime_shares(ts: pl.DataFrame) -> dict[str, float]:
    """Share of trading days spent in each regime."""
    counts = ts.group_by("regime").len()
    total = counts["len"].sum()
    shares = {row["regime"]: row["len"] / total for row in counts.iter_rows(named=True)}
    return {name: shares.get(name, 0.0) for name in (BACKWARDATION, CONTANGO, FLAT)}
