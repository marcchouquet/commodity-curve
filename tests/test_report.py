"""Smoke test: the full report runs on the committed snapshot."""

import datetime as dt
from pathlib import Path

import polars as pl
import pytest

from commodity_curve import eia
from commodity_curve.cli import main
from commodity_curve.report import CHART_FILES, SUMMARY_FILE, build_report

SNAPSHOT = Path(__file__).resolve().parents[1] / "data" / "eia_daily.csv"


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    out_dir = tmp_path_factory.mktemp("docs")
    result = build_report(eia.load_snapshot(SNAPSHOT), out_dir)
    return out_dir, result


def test_report_writes_charts_and_summary(report):
    out_dir, result = report
    assert {p.name for p in result.files} == {*CHART_FILES, SUMMARY_FILE}
    for name in CHART_FILES:
        text = (out_dir / name).read_text(encoding="utf-8")
        assert text.lstrip().startswith("<svg")
        assert "NaN" not in text


def test_summary_reports_latest_futures_date(report):
    out_dir, result = report
    prices = eia.load_snapshot(SNAPSHOT)
    latest = prices.filter(pl.col("wti_m1").is_not_null())["date"].max()
    summary = (out_dir / SUMMARY_FILE).read_text(encoding="utf-8")
    assert f"## Latest futures curve ({latest})" in summary
    assert result.figures["futures_end"] == latest


def _overlaps(windows: pl.DataFrame, start: dt.date, end: dt.date) -> bool:
    return windows.filter((pl.col("start") <= end) & (pl.col("end") >= start)).height > 0


def test_floating_storage_windows_found_in_known_gluts(report):
    _, result = report
    windows = result.figures["floating_windows"]
    assert _overlaps(windows, dt.date(2009, 1, 1), dt.date(2009, 3, 1))
    assert _overlaps(windows, dt.date(2015, 1, 1), dt.date(2016, 4, 1))
    assert _overlaps(windows, dt.date(2020, 3, 1), dt.date(2020, 5, 1))
    # and none in the long backwardation of 2021-2023
    assert not _overlaps(windows, dt.date(2021, 1, 1), dt.date(2023, 12, 1))


def test_cli_report_accepts_assumptions(tmp_path):
    code = main(
        [
            "report",
            "--snapshot",
            str(SNAPSHOT),
            "--out-dir",
            str(tmp_path),
            "--vlcc-rate",
            "100000",
            "--financing-rate",
            "0.02",
        ]
    )
    assert code == 0
    summary = (tmp_path / SUMMARY_FILE).read_text(encoding="utf-8")
    assert "100,000 USD/day on 2,000,000 bbl" in summary
    assert "| Financing | 2.0% a year |" in summary
