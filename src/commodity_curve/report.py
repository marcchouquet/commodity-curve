"""Build the charts and the markdown summary from the committed snapshot."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from commodity_curve import charts
from commodity_curve.crack import crack_series
from commodity_curve.curve import (
    DEFAULT_FLAT_BAND,
    WTI_CONTRACTS,
    regime,
    regime_shares,
    spread,
    term_structure,
)
from commodity_curve.storage import (
    CarryAssumptions,
    carry_margin,
    monthly_mean,
    paying_months,
    paying_windows,
    sensitivity,
    vlcc_storage_cost,
)

VLCC_RATE_GRID = (20_000, 40_000, 60_000, 80_000, 100_000, 150_000)
TANK_COST_GRID = (0.25, 0.50, 0.75, 1.00)
FINANCING_GRID = (0.02, 0.05, 0.08)
ROLL_CLIP_PCT = 100.0

SUMMARY_FILE = "summary.md"
CHART_FILES = (
    "storage_economics.svg",
    "term_structure.svg",
    "crack_spread.svg",
    "brent_wti.svg",
)


@dataclass
class ReportResult:
    figures: dict[str, object] = field(default_factory=dict)
    files: list[Path] = field(default_factory=list)


def _usd(x: float, signed: bool = False) -> str:
    return f"{x:+.2f}" if signed else f"{x:.2f}"


def _pct(x: float | None, signed: bool = True) -> str:
    if x is None:
        return "n/a"
    return f"{x * 100:+.1f}%" if signed else f"{x * 100:.1f}%"


def _month(d: dt.date) -> str:
    return d.strftime("%b %Y")


def _window_label(start: dt.date, end: dt.date) -> str:
    return _month(start) if start == end else f"{_month(start)} to {_month(end)}"


def _table(header: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(lines)


def _windows_with_spread(windows: pl.DataFrame, brent_wti_monthly: pl.DataFrame) -> pl.DataFrame:
    """Attach the mean Brent-minus-WTI spread over each window's months."""
    means = []
    for row in windows.iter_rows(named=True):
        sel = brent_wti_monthly.filter(pl.col("month").is_between(row["start"], row["end"]))
        means.append(sel["brent_wti_m1"].mean())
    return windows.with_columns(pl.Series("brent_wti_m1", means, dtype=pl.Float64))


def _years_text(months: pl.DataFrame) -> str:
    """'2009 (2), 2020 (1)': calendar years and how many paying months each had."""
    if months.is_empty():
        return "none"
    counts = months.group_by(pl.col("month").dt.year().alias("year")).len().sort("year")
    return ", ".join(f"{r['year']} ({r['len']})" for r in counts.iter_rows(named=True))


def _grid_cells(sens: pl.DataFrame) -> list[list[int]]:
    """Reshape the long sensitivity frame (cost-major, rate-minor) into rows of cells."""
    n = len(FINANCING_GRID)
    months = sens["months_paying"].to_list()
    return [months[i : i + n] for i in range(0, len(months), n)]


def _windows_table(windows: pl.DataFrame) -> str:
    rows = [
        [
            _window_label(r["start"], r["end"]),
            str(r["months"]),
            _usd(r["mean_margin"]),
            _usd(r["peak_margin"]),
            _usd(r["cumulative_margin"]),
            "n/a" if r["brent_wti_m1"] is None else _usd(r["brent_wti_m1"], signed=True),
        ]
        for r in windows.iter_rows(named=True)
    ]
    header = [
        "Window",
        "Months",
        "Mean margin",
        "Best month",
        "Cumulative",
        "Brent - WTI M1",
    ]
    return _table(header, rows)


def build_report(
    prices: pl.DataFrame,
    out_dir: Path,
    assumptions: CarryAssumptions | None = None,
    snapshot_name: str = "data/eia_daily.csv",
) -> ReportResult:
    a = assumptions or CarryAssumptions()
    out_dir.mkdir(parents=True, exist_ok=True)
    result = ReportResult()
    fig = result.figures

    # --- term structure -------------------------------------------------------------
    ts = term_structure(prices)
    first, latest_row = ts.row(0, named=True), ts.row(-1, named=True)
    latest_date: dt.date = latest_row["date"]
    shares = regime_shares(ts)
    in_range = prices.filter(pl.col("date").is_between(first["date"], latest_date))
    dropped = in_range.filter(
        pl.col("wti_m1").is_not_null()
        & pl.any_horizontal(pl.col(c).is_null() for c in WTI_CONTRACTS[1:])
    ).height
    fig.update(
        dropped_days=dropped,
        futures_start=first["date"],
        futures_end=latest_date,
        trading_days=ts.height,
        latest=latest_row,
        regime_shares=shares,
    )

    # --- storage economics ----------------------------------------------------------
    vlcc_cost = a.vlcc_usd_bbl_month
    floating = carry_margin(prices, vlcc_cost, a.financing_rate, a.hold_months)
    onshore = carry_margin(prices, a.tank_usd_bbl_month, a.financing_rate, a.hold_months)
    floating_m = monthly_mean(floating, ["contango", "carry", "margin"])
    onshore_m = monthly_mean(onshore, ["carry", "margin"])
    n_months = floating_m.height

    brent_wti_m1 = monthly_mean(
        prices.filter(pl.col("brent_spot").is_not_null() & pl.col("wti_m1").is_not_null()).select(
            "date", spread("brent_spot", "wti_m1").alias("brent_wti_m1")
        ),
        ["brent_wti_m1"],
    )
    floating_w = _windows_with_spread(paying_windows(floating_m), brent_wti_m1)
    onshore_w = _windows_with_spread(paying_windows(onshore_m), brent_wti_m1)
    top_floating = floating_w.sort("cumulative_margin", descending=True).head(3)
    fig.update(
        vlcc_usd_bbl_month=vlcc_cost,
        floating_windows=floating_w,
        onshore_windows=onshore_w,
        floating_months=int(floating_w["months"].sum()),
        onshore_months=int(onshore_w["months"].sum()),
        storage_months_total=n_months,
        top_floating=top_floating,
        latest_floating_margin=floating.row(-1, named=True)["margin"],
        latest_onshore_margin=onshore.row(-1, named=True)["margin"],
        latest_contango=floating.row(-1, named=True)["contango"],
    )

    vlcc_costs = [vlcc_storage_cost(r, a.vlcc_cargo_bbl, a.days_per_month) for r in VLCC_RATE_GRID]
    sens_float = sensitivity(prices, vlcc_costs, FINANCING_GRID, a.hold_months)
    sens_tank = sensitivity(prices, TANK_COST_GRID, FINANCING_GRID, a.hold_months)
    fig["charter_years"] = [
        _years_text(paying_months(prices, cost, a.financing_rate, a.hold_months))
        for cost in vlcc_costs
    ]

    # --- crack spread ---------------------------------------------------------------
    crack = crack_series(prices)
    crack_m = monthly_mean(crack, ["crack_321"])
    crack_peak = crack_m.sort("crack_321", descending=True).row(0, named=True)
    crack_low = crack_m.sort("crack_321").row(0, named=True)
    fig.update(
        crack_start=crack["date"].min(),
        crack_latest_date=crack["date"].max(),
        crack_latest=crack.row(-1, named=True)["crack_321"],
        crack_mean=crack["crack_321"].mean(),
        crack_peak_month=crack_peak,
        crack_low_month=crack_low,
    )

    # --- Brent minus WTI, spot ------------------------------------------------------
    bw = prices.filter(
        pl.col("brent_spot").is_not_null() & pl.col("wti_spot").is_not_null()
    ).select("date", spread("brent_spot", "wti_spot").alias("brent_wti"))
    bw_m = monthly_mean(bw, ["brent_wti"])
    bw_latest = bw.row(-1, named=True)
    one_year_ago = bw_latest["date"] - dt.timedelta(days=365)
    bw_12m = bw.filter(pl.col("date") > one_year_ago)["brent_wti"].mean()
    bw_peak = bw_m.sort("brent_wti", descending=True).row(0, named=True)
    fig.update(brent_wti_latest=bw_latest, brent_wti_12m=bw_12m, brent_wti_peak=bw_peak)

    # --- charts ---------------------------------------------------------------------
    assumption_line = (
        f"Assumptions: VLCC ${a.vlcc_tc_usd_day:,.0f}/day on {a.vlcc_cargo_bbl / 1e6:.1f} "
        f"million bbl (${vlcc_cost:.2f}/bbl/month), tank ${a.tank_usd_bbl_month:.2f}/bbl/month, "
        f"financing {a.financing_rate:.0%} a year on the contract 1 price."
    )
    storage_monthly = floating_m.select(
        "month", "contango", pl.col("carry").alias("carry_floating")
    ).join(onshore_m.select("month", pl.col("carry").alias("carry_onshore")), on="month")
    hold = a.hold_months
    labels = {
        "contango": f"Contango per month, (M{1 + hold} - M1) / {hold}",
        "carry_floating": "Floating storage carry (VLCC)",
        "carry_onshore": "Onshore tank carry",
    }
    result.files.append(
        charts.save_svg(
            charts.storage_chart(
                storage_monthly,
                floating_w,
                top_floating,
                labels,
                [
                    "Storage pays when contango per month is above the carry line. Shaded: "
                    "months in which floating storage paid; labelled: the three largest windows "
                    "by cumulative margin.",
                    assumption_line,
                ],
            ),
            out_dir / CHART_FILES[0],
        )
    )

    ts_m = monthly_mean(ts, ["m1_m4", "roll_yield"]).with_columns(
        regime("m1_m4").alias("regime"), (pl.col("roll_yield") * 100).alias("roll_yield_pct")
    )
    off_scale = ts_m.filter(pl.col("roll_yield_pct").abs() > ROLL_CLIP_PCT)
    off_text = ", ".join(
        f"{_month(r['month'])} ({r['roll_yield_pct']:+.0f}%)"
        for r in off_scale.iter_rows(named=True)
    )
    ts_subtitle = [
        "Top: front minus fourth contract; positive is backwardation. "
        "Bottom: roll yield of a long front-month position, ln(M1/M2) x 12.",
    ]
    if off_text:
        ts_subtitle.append(
            f"Roll yield axis clipped at +/-{ROLL_CLIP_PCT:.0f}%; off scale: {off_text}."
        )
    result.files.append(
        charts.save_svg(
            charts.term_structure_chart(ts_m, ROLL_CLIP_PCT, ts_subtitle),
            out_dir / CHART_FILES[1],
        )
    )

    result.files.append(
        charts.save_svg(
            charts.line_with_labels(
                crack_m,
                "crack_321",
                "3-2-1 crack spread, NYMEX front month, monthly average",
                [
                    "(2 x RBOB gasoline + 1 x NY Harbor ULSD - 3 x WTI) / 3, "
                    "product prices converted at 42 gallons per barrel.",
                ],
                "USD per barrel of crude",
                above=[crack_peak["month"]],
                left=[crack_low["month"]],
            ),
            out_dir / CHART_FILES[2],
        )
    )

    result.files.append(
        charts.save_svg(
            charts.line_with_labels(
                bw_m,
                "brent_wti",
                "Brent minus WTI Cushing, spot, monthly average",
                ["Europe Brent spot FOB minus WTI Cushing spot FOB. Positive: Brent above WTI."],
                "USD/bbl",
                above=[bw_peak["month"]],
            ),
            out_dir / CHART_FILES[3],
        )
    )

    # --- markdown summary -----------------------------------------------------------
    summary = _summary_markdown(fig, a, sens_float, sens_tank, snapshot_name)
    summary_path = out_dir / SUMMARY_FILE
    summary_path.write_text(summary, encoding="utf-8")
    result.files.append(summary_path)
    return result


def _summary_markdown(
    fig: dict,
    a: CarryAssumptions,
    sens_float: pl.DataFrame,
    sens_tank: pl.DataFrame,
    snapshot_name: str,
) -> str:
    latest = fig["latest"]
    hold = a.hold_months
    shares = fig["regime_shares"]
    bw_latest = fig["brent_wti_latest"]
    out: list[str] = []
    out.append("# Summary\n")
    out.append(
        f"Generated by `commodity-curve report` from `{snapshot_name}`. Spreads are near minus "
        "far contract, so a positive spread is backwardation and a negative one contango. "
        "Figures are computed, not typed in.\n"
    )
    out.append(
        f"Coverage: WTI contracts 1 to 4 from {fig['futures_start']} to {fig['futures_end']} "
        f"({fig['trading_days']:,} trading days with all four contracts; {fig['dropped_days']} "
        "days on which EIA has contract 1 but not all of contracts 2 to 4 are left out, not "
        "filled). The EIA futures page states that prices after 5 April 2024 are not available. "
        f"3-2-1 crack from {fig['crack_start']}. Spot prices to {bw_latest['date']}.\n"
    )

    out.append(f"## Latest futures curve ({latest['date']})\n")
    out.append(
        _table(
            ["Metric", "Value"],
            [
                [
                    "WTI contracts 1 / 2 / 3 / 4, USD/bbl",
                    " / ".join(_usd(latest[c]) for c in ("wti_m1", "wti_m2", "wti_m3", "wti_m4")),
                ],
                [
                    "M1 - M2 spread",
                    f"{_usd(latest['m1_m2'], True)} USD/bbl ({_pct(latest['m1_m2_ann'])} a year)",
                ],
                [
                    "M1 - M4 spread",
                    f"{_usd(latest['m1_m4'], True)} USD/bbl ({_pct(latest['m1_m4_ann'])} a year)",
                ],
                ["Regime (M1 - M4)", latest["regime"]],
                ["Roll yield, ln(M1/M2) x 12", _pct(latest["roll_yield"])],
                ["3-2-1 crack, front month", f"{_usd(fig['crack_latest'])} USD/bbl"],
                [
                    f"Contango per month over a {hold}-month hold",
                    f"{_usd(fig['latest_contango'], True)} USD/bbl",
                ],
                [
                    "Onshore storage margin",
                    f"{_usd(fig['latest_onshore_margin'], True)} USD/bbl/month",
                ],
                [
                    "Floating storage margin",
                    f"{_usd(fig['latest_floating_margin'], True)} USD/bbl/month",
                ],
            ],
        )
        + "\n"
    )

    out.append(f"## Regime history, {fig['futures_start']} to {fig['futures_end']}\n")
    out.append(
        f"Classified on the M1 - M4 spread; flat means within +/-{DEFAULT_FLAT_BAND:.2f} "
        "USD/bbl.\n\n"
        + _table(
            ["Regime", "Share of trading days"],
            [[name, _pct(share, signed=False)] for name, share in shares.items()],
        )
        + "\n"
    )

    out.append("## Storage economics\n")
    out.append(
        f"Margin = contango per month over a {hold}-month hold, (M{1 + hold} - M1) / {hold}, "
        "minus carry. Carry = storage cost + financing rate x contract 1 price / 12 "
        "(price floored at zero). A month counts as paying when its average daily margin is "
        "positive; consecutive paying months form a window. All figures in USD/bbl per month "
        "except Cumulative (sum of monthly margins, USD/bbl) and Brent - WTI M1 (mean over "
        "the window, USD/bbl).\n"
    )
    out.append(
        _table(
            ["Assumption", "Value"],
            [
                [
                    "VLCC time charter",
                    f"{a.vlcc_tc_usd_day:,.0f} USD/day on {a.vlcc_cargo_bbl:,.0f} bbl, "
                    f"{a.days_per_month:.0f}-day month = {fig['vlcc_usd_bbl_month']:.2f} "
                    "USD/bbl/month",
                ],
                ["Onshore tank", f"{a.tank_usd_bbl_month:.2f} USD/bbl/month"],
                ["Financing", f"{a.financing_rate:.1%} a year"],
                ["Hold", f"{hold} months (contract 1 bought, contract {1 + hold} sold)"],
            ],
        )
        + "\n"
    )
    total = fig["storage_months_total"]
    fw, ow = fig["floating_windows"], fig["onshore_windows"]
    out.append(
        f"### Floating storage: {fig['floating_months']} paying months of {total}, "
        f"in {fw.height} windows\n"
    )
    out.append(_windows_table(fw) + "\n")
    top = fig["top_floating"]
    out.append(
        "Largest floating-storage windows by cumulative margin: "
        + "; ".join(
            f"{_window_label(r['start'], r['end'])} ({_usd(r['cumulative_margin'])} USD/bbl)"
            for r in top.iter_rows(named=True)
        )
        + ".\n"
    )
    out.append(
        f"### Onshore storage: {fig['onshore_months']} paying months of {total}, "
        f"in {ow.height} windows\n"
    )
    out.append(_windows_table(ow) + "\n")

    out.append(f"### Sensitivity: floating storage, paying months of {total}\n")
    rate_header = [f"Financing {r:.0%}" for r in FINANCING_GRID]
    rows = [
        [f"{rate:,} USD/day ({cost:.2f}/bbl/month)", *map(str, cells), years]
        for rate, cost, cells, years in zip(
            VLCC_RATE_GRID,
            sens_float["storage_usd_bbl_month"].unique(maintain_order=True),
            _grid_cells(sens_float),
            fig["charter_years"],
            strict=True,
        )
    ]
    years_header = f"Years (paying months) at {a.financing_rate:.0%} financing"
    out.append(_table(["VLCC time charter", *rate_header, years_header], rows) + "\n")
    out.append(f"### Sensitivity: onshore storage, paying months of {total}\n")
    rows = [
        [f"{cost:.2f} USD/bbl/month", *map(str, cells)]
        for cost, cells in zip(TANK_COST_GRID, _grid_cells(sens_tank), strict=True)
    ]
    out.append(_table(["Tank cost", *rate_header], rows) + "\n")

    peak, low = fig["crack_peak_month"], fig["crack_low_month"]
    out.append("## 3-2-1 crack spread (front month)\n")
    out.append(
        _table(
            ["Metric", "USD/bbl"],
            [
                [f"Latest ({fig['crack_latest_date']})", _usd(fig["crack_latest"])],
                [f"Mean of daily values since {fig['crack_start']}", _usd(fig["crack_mean"])],
                [f"Highest monthly average ({_month(peak['month'])})", _usd(peak["crack_321"])],
                [f"Lowest monthly average ({_month(low['month'])})", _usd(low["crack_321"])],
            ],
        )
        + "\n"
    )

    bw_peak = fig["brent_wti_peak"]
    out.append("## Brent minus WTI, spot\n")
    out.append(
        _table(
            ["Metric", "USD/bbl"],
            [
                [f"Latest ({bw_latest['date']})", _usd(bw_latest["brent_wti"], True)],
                ["Mean over the last 365 days", _usd(fig["brent_wti_12m"], True)],
                [
                    f"Widest monthly average ({_month(bw_peak['month'])})",
                    _usd(bw_peak["brent_wti"], True),
                ],
            ],
        )
        + "\n"
    )
    return "\n".join(out)
