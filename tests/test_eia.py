import datetime as dt
import io
from pathlib import Path

import polars as pl
import pytest
import xlrd

from commodity_curve import eia

SNAPSHOT = Path(__file__).resolve().parents[1] / "data" / "eia_daily.csv"


class FakeSheet:
    """Minimal stand-in for an xlrd sheet: a list of (type, value) cell pairs per row."""

    def __init__(self, rows):
        self.rows = rows
        self.nrows = len(rows)

    def cell_type(self, rowx, colx):
        return self.rows[rowx][colx][0]

    def cell_value(self, rowx, colx):
        return self.rows[rowx][colx][1]


TEXT, NUMBER, DATE, EMPTY = (
    xlrd.XL_CELL_TEXT,
    xlrd.XL_CELL_NUMBER,
    xlrd.XL_CELL_DATE,
    xlrd.XL_CELL_EMPTY,
)
HEADER = [
    [(TEXT, "Back to Contents"), (TEXT, "Data 1: Cushing, OK Crude Oil Future Contract 1")],
    [(TEXT, "Sourcekey"), (TEXT, "RCLC1")],
    [(TEXT, "Date"), (TEXT, "Cushing, OK Crude Oil Future Contract 1 (Dollars per Barrel)")],
]


def test_series_urls_follow_the_eia_pattern():
    s = next(x for x in eia.SERIES if x.series_id == "RCLC1")
    assert s.url == "https://www.eia.gov/dnav/pet/hist_xls/RCLC1d.xls"
    assert s.filename == "RCLC1d.xls"
    columns = [x.column for x in eia.SERIES]
    assert len(columns) == len(set(columns))
    for x in eia.SERIES:
        eia.check_url(x.url)


@pytest.mark.parametrize(
    "url",
    [
        "http://www.eia.gov/dnav/pet/hist_xls/RCLC1d.xls",
        "https://example.com/RCLC1d.xls",
        "https://www.eia.gov.example.com/RCLC1d.xls",
    ],
)
def test_check_url_refuses_other_hosts(url):
    with pytest.raises(ValueError):
        eia.check_url(url)


def test_check_xls_bytes():
    eia.check_xls_bytes(eia.OLE_MAGIC + b"rest", "u")
    with pytest.raises(ValueError):
        eia.check_xls_bytes(b"<!DOCTYPE html>", "u")


def test_parse_sheet_reads_sorts_and_skips_blank_values():
    # Excel serials (1900 date system): 45386 = 2024-04-04, 45387 = 2024-04-05
    sheet = FakeSheet(
        [
            *HEADER,
            [(DATE, 45387.0), (NUMBER, 86.91)],
            [(DATE, 45386.0), (NUMBER, 86.59)],
            [(DATE, 45385.0), (EMPTY, "")],
        ]
    )
    frame = eia.parse_sheet(sheet, datemode=0, expected_id="RCLC1")
    assert frame["date"].to_list() == [dt.date(2024, 4, 4), dt.date(2024, 4, 5)]
    assert frame["value"].to_list() == [86.59, 86.91]


def test_parse_sheet_checks_source_key_and_duplicates():
    sheet = FakeSheet([*HEADER, [(DATE, 45387.0), (NUMBER, 1.0)]])
    with pytest.raises(ValueError, match="source key"):
        eia.parse_sheet(sheet, 0, expected_id="RCLC2")
    dup = FakeSheet([*HEADER, [(DATE, 45387.0), (NUMBER, 1.0)], [(DATE, 45387.0), (NUMBER, 2.0)]])
    with pytest.raises(ValueError, match="duplicate"):
        eia.parse_sheet(dup, 0)


def test_combine_outer_joins_on_date():
    a = pl.DataFrame({"date": [dt.date(2020, 1, 2), dt.date(2020, 1, 3)], "value": [1.0, 2.0]})
    b = pl.DataFrame({"date": [dt.date(2020, 1, 3), dt.date(2020, 1, 6)], "value": [5.0, 6.0]})
    wide = eia.combine({"x": a, "y": b})
    assert wide.columns == ["date", "x", "y"]
    assert wide["date"].to_list() == [dt.date(2020, 1, 2), dt.date(2020, 1, 3), dt.date(2020, 1, 6)]
    assert wide["x"].to_list() == [1.0, 2.0, None]
    assert wide["y"].to_list() == [None, 5.0, 6.0]


def test_snapshot_round_trip(tmp_path):
    frame = pl.DataFrame(
        {"date": [dt.date(2020, 4, 20)], **{s.column: [1.5] for s in eia.SERIES}},
        schema=eia.SNAPSHOT_SCHEMA,
    )
    path = tmp_path / "snap.csv"
    eia.write_snapshot(frame, path)
    assert eia.load_snapshot(path).equals(frame)


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_download_writes_files_and_retries(tmp_path, monkeypatch):
    calls = []

    def fake_urlopen(request, timeout):
        calls.append(request.full_url)
        if len(calls) == 1:
            raise ConnectionResetError("dropped")
        return _Response(eia.OLE_MAGIC + b"workbook")

    monkeypatch.setattr(eia.urllib.request, "urlopen", fake_urlopen)
    series = eia.SERIES[:1]
    results = eia.download(series, raw_dir=tmp_path, retries=2, wait_seconds=0)
    assert calls == [series[0].url, series[0].url]
    path = tmp_path / series[0].filename
    assert results == [(series[0], path, len(eia.OLE_MAGIC) + 8)]
    assert path.read_bytes().startswith(eia.OLE_MAGIC)


def test_download_gives_up_after_retries(tmp_path, monkeypatch):
    def always_fail(request, timeout):
        raise TimeoutError("slow")

    monkeypatch.setattr(eia.urllib.request, "urlopen", always_fail)
    with pytest.raises(ConnectionError):
        eia.download(eia.SERIES[:1], raw_dir=tmp_path, retries=2, wait_seconds=0)


def test_committed_snapshot_is_consistent():
    prices = eia.load_snapshot(SNAPSHOT)
    assert prices.columns == list(eia.SNAPSHOT_SCHEMA)
    assert prices["date"].is_sorted()
    assert prices["date"].n_unique() == prices.height
    assert SNAPSHOT.stat().st_size < 5_000_000
    # The day before the May 2020 contract expired, WTI contract 1 settled below zero.
    day = prices.filter(pl.col("date") == dt.date(2020, 4, 20)).row(0, named=True)
    assert day["wti_m1"] == -37.63
