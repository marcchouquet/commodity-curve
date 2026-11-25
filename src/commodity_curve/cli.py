"""Command line: ``commodity-curve fetch`` and ``commodity-curve report``."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from commodity_curve import eia
from commodity_curve.report import build_report
from commodity_curve.storage import CarryAssumptions

DEFAULT_RAW_DIR = Path("data/raw")
DEFAULT_SNAPSHOT = Path("data/eia_daily.csv")
DEFAULT_OUT_DIR = Path("docs")


def _parser() -> argparse.ArgumentParser:
    defaults = CarryAssumptions()
    parser = argparse.ArgumentParser(
        prog="commodity-curve",
        description="WTI futures curve analytics from free EIA data.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    fetch = sub.add_parser("fetch", help="download EIA workbooks and rebuild the snapshot")
    fetch.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR)
    fetch.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)

    report = sub.add_parser("report", help="write charts and summary.md from the snapshot")
    report.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
    report.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    report.add_argument(
        "--vlcc-rate",
        type=float,
        default=defaults.vlcc_tc_usd_day,
        help="VLCC time-charter rate, USD/day (default: %(default)s)",
    )
    report.add_argument(
        "--tank-cost",
        type=float,
        default=defaults.tank_usd_bbl_month,
        help="onshore tank storage cost, USD/bbl/month (default: %(default)s)",
    )
    report.add_argument(
        "--financing-rate",
        type=float,
        default=defaults.financing_rate,
        help="annual financing rate as a decimal (default: %(default)s)",
    )
    report.add_argument(
        "--hold-months",
        type=int,
        choices=(1, 2, 3),
        default=defaults.hold_months,
        help="storage hold in months, sells contract 1 + hold (default: %(default)s)",
    )
    return parser


def _fetch(args: argparse.Namespace) -> int:
    for series, path, size in eia.download(raw_dir=args.raw_dir):
        print(f"{series.series_id:<26} {size:>9,} bytes  {series.url}  ->  {path}")
    snapshot = eia.build_snapshot(args.raw_dir)
    eia.write_snapshot(snapshot, args.snapshot)
    first, last = snapshot["date"].min(), snapshot["date"].max()
    print(f"snapshot: {args.snapshot} ({snapshot.height:,} rows, {first} to {last})")
    return 0


def _report(args: argparse.Namespace) -> int:
    assumptions = CarryAssumptions(
        tank_usd_bbl_month=args.tank_cost,
        vlcc_tc_usd_day=args.vlcc_rate,
        financing_rate=args.financing_rate,
        hold_months=args.hold_months,
    )
    prices = eia.load_snapshot(args.snapshot)
    result = build_report(prices, args.out_dir, assumptions, args.snapshot.as_posix())
    for path in result.files:
        print(f"wrote {path}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "fetch":
        return _fetch(args)
    return _report(args)
