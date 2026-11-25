"""Download, parse and combine EIA daily price series.

Every series comes from the EIA petroleum price pages (public domain). Each one is
published as a legacy Excel workbook at a stable URL; the sheet "Data 1" holds three
header rows (title, source key, column names) followed by one row per trading day.
"""

from __future__ import annotations

import time
import urllib.request
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import urlparse

import polars as pl
import xlrd

EIA_HOST = "www.eia.gov"
XLS_URL = "https://www.eia.gov/dnav/pet/hist_xls/{series_id}d.xls"
USER_AGENT = "commodity-curve/0.1 (python-urllib)"
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # signature of a legacy .xls workbook

DATA_SHEET = "Data 1"
SOURCE_KEY_ROW = 1
FIRST_DATA_ROW = 3


@dataclass(frozen=True)
class Series:
    """One EIA daily series and the column name it gets in the snapshot."""

    column: str
    series_id: str
    description: str
    unit: str

    @property
    def url(self) -> str:
        return XLS_URL.format(series_id=self.series_id)

    @property
    def filename(self) -> str:
        return f"{self.series_id}d.xls"


SERIES: tuple[Series, ...] = (
    Series("wti_m1", "RCLC1", "NYMEX WTI (Cushing) crude oil futures, contract 1", "USD/bbl"),
    Series("wti_m2", "RCLC2", "NYMEX WTI (Cushing) crude oil futures, contract 2", "USD/bbl"),
    Series("wti_m3", "RCLC3", "NYMEX WTI (Cushing) crude oil futures, contract 3", "USD/bbl"),
    Series("wti_m4", "RCLC4", "NYMEX WTI (Cushing) crude oil futures, contract 4", "USD/bbl"),
    Series(
        "rbob_m1",
        "EER_EPMRR_PE1_Y35NY_DPG",
        "NYMEX New York Harbor RBOB regular gasoline futures, contract 1",
        "USD/gal",
    ),
    Series(
        "ulsd_m1",
        "EER_EPD2F_PE1_Y35NY_DPG",
        "NYMEX New York Harbor No. 2 heating oil (ULSD specification) futures, contract 1",
        "USD/gal",
    ),
    Series("brent_spot", "RBRTE", "Europe Brent spot price FOB", "USD/bbl"),
    Series("wti_spot", "RWTC", "WTI Cushing, Oklahoma spot price FOB", "USD/bbl"),
)

SNAPSHOT_SCHEMA: dict[str, pl.DataType] = {
    "date": pl.Date(),
    **{s.column: pl.Float64() for s in SERIES},
}


class Sheet(Protocol):
    """The subset of ``xlrd.sheet.Sheet`` used by :func:`parse_sheet`."""

    nrows: int

    def cell_type(self, rowx: int, colx: int) -> int: ...

    def cell_value(self, rowx: int, colx: int) -> object: ...


def check_url(url: str) -> None:
    """Refuse any download that does not go to eia.gov over HTTPS."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != EIA_HOST:
        raise ValueError(f"refusing to download from {url!r}: only https://{EIA_HOST} is allowed")


def check_xls_bytes(payload: bytes, url: str) -> None:
    """EIA returns an HTML page instead of a workbook on some errors; catch that early."""
    if not payload.startswith(OLE_MAGIC):
        raise ValueError(f"{url} did not return an .xls workbook ({len(payload)} bytes)")


def download(
    series: Iterable[Series] = SERIES,
    raw_dir: Path = Path("data/raw"),
    retries: int = 3,
    wait_seconds: float = 5.0,
    timeout: float = 60.0,
) -> list[tuple[Series, Path, int]]:
    """Download each series workbook into ``raw_dir``; return (series, path, bytes)."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for s in series:
        check_url(s.url)
        payload = _get_with_retries(s.url, retries, wait_seconds, timeout)
        check_xls_bytes(payload, s.url)
        path = raw_dir / s.filename
        tmp = path.with_suffix(".part")
        tmp.write_bytes(payload)
        tmp.replace(path)
        results.append((s, path, len(payload)))
    return results


def _get_with_retries(url: str, retries: int, wait_seconds: float, timeout: float) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except OSError as exc:  # URLError, timeouts and connection resets are OSErrors
            last_error = exc
            if attempt < retries:
                time.sleep(wait_seconds)
    raise ConnectionError(f"could not download {url} after {retries} attempts") from last_error


def parse_sheet(sheet: Sheet, datemode: int, expected_id: str | None = None) -> pl.DataFrame:
    """Turn an EIA "Data 1" sheet into a two-column frame (date, value).

    Rows whose value cell is not numeric (blank or "NA") are skipped.
    """
    if expected_id is not None:
        found = sheet.cell_value(SOURCE_KEY_ROW, 1)
        if found != expected_id:
            raise ValueError(f"expected source key {expected_id!r}, found {found!r}")
    dates, values = [], []
    for row in range(FIRST_DATA_ROW, sheet.nrows):
        if sheet.cell_type(row, 1) != xlrd.XL_CELL_NUMBER:
            continue
        if sheet.cell_type(row, 0) not in (xlrd.XL_CELL_DATE, xlrd.XL_CELL_NUMBER):
            raise ValueError(f"row {row}: date cell is not a date")
        serial = float(sheet.cell_value(row, 0))  # type: ignore[arg-type]
        dates.append(xlrd.xldate_as_datetime(serial, datemode).date())
        values.append(float(sheet.cell_value(row, 1)))  # type: ignore[arg-type]
    frame = pl.DataFrame(
        {"date": dates, "value": values}, schema={"date": pl.Date, "value": pl.Float64}
    )
    if frame["date"].is_duplicated().any():
        raise ValueError("duplicate dates in sheet")
    return frame.sort("date")


def parse_xls(path: Path, expected_id: str | None = None) -> pl.DataFrame:
    book = xlrd.open_workbook(path)
    return parse_sheet(book.sheet_by_name(DATA_SHEET), book.datemode, expected_id)


def combine(frames: Mapping[str, pl.DataFrame]) -> pl.DataFrame:
    """Outer-join (date, value) frames into one wide frame, one column per series."""
    wide: pl.DataFrame | None = None
    for column, frame in frames.items():
        renamed = frame.rename({"value": column})
        wide = renamed if wide is None else wide.join(renamed, on="date", how="full", coalesce=True)
    if wide is None:
        raise ValueError("no frames to combine")
    return wide.sort("date")


def build_snapshot(raw_dir: Path = Path("data/raw")) -> pl.DataFrame:
    frames = {s.column: parse_xls(raw_dir / s.filename, s.series_id) for s in SERIES}
    return combine(frames).select(list(SNAPSHOT_SCHEMA))


def write_snapshot(frame: pl.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.write_csv(path)


def load_snapshot(path: Path) -> pl.DataFrame:
    return pl.read_csv(path, schema=SNAPSHOT_SCHEMA)
