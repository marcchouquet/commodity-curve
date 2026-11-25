"""Static charts (Altair specs rendered to SVG with vl-convert)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import altair as alt
import polars as pl
import vl_convert

SURFACE = "#fcfcfb"
INK = "#0b0b0b"
INK_2 = "#52514e"
MUTED = "#898781"
GRID = "#e1e0d9"
AXIS = "#c3c2b7"
BAND = "#ebeae4"
BLUE = "#2a78d6"
ORANGE = "#eb6834"
AQUA = "#1baf7a"
FONT = "Segoe UI, Helvetica, Arial, sans-serif"

WIDTH = 760


def _records(frame: pl.DataFrame) -> list[dict]:
    """Rows as plain dicts with ISO date strings, so Vega-Lite parses them as dates."""
    return [
        {k: (v.isoformat() if isinstance(v, dt.date) else v) for k, v in row.items()}
        for row in frame.iter_rows(named=True)
    ]


def _style(chart: alt.TopLevelMixin) -> alt.TopLevelMixin:
    return (
        chart.configure(background=SURFACE, font=FONT, padding=16)
        .configure_view(stroke=None)
        .configure_axis(
            gridColor=GRID,
            domainColor=AXIS,
            tickColor=AXIS,
            labelColor=INK_2,
            titleColor=INK_2,
            labelFontSize=11,
            titleFontSize=11,
            titleFontWeight="normal",
        )
        .configure_title(
            color=INK,
            subtitleColor=INK_2,
            fontSize=15,
            subtitleFontSize=11,
            anchor="start",
            offset=12,
        )
        .configure_legend(
            orient="top",
            direction="horizontal",
            labelColor=INK_2,
            titleColor=INK_2,
            labelFontSize=11,
            labelLimit=400,
            symbolStrokeWidth=2,
            title=None,
        )
    )


def _month_axis(domain: tuple[dt.date, dt.date] | None = None) -> alt.X:
    # padding=0: bar marks otherwise get a few pixels of continuous padding, which would
    # misalign stacked panels that share the same months.
    scale = (
        alt.Scale(domain=[d.isoformat() for d in domain], padding=0) if domain else alt.Undefined
    )
    return alt.X(
        "month:T", title=None, scale=scale, axis=alt.Axis(format="%Y", tickCount=12, grid=False)
    )


def _zero_rule() -> alt.Chart:
    return alt.Chart(alt.Data(values=[{"y": 0}])).mark_rule(color=AXIS).encode(y="y:Q")


def _year_span(start: dt.date, end: dt.date) -> str:
    return str(start.year) if start.year == end.year else f"{start.year}-{end.year % 100:02d}"


def storage_chart(
    monthly: pl.DataFrame,
    windows: pl.DataFrame,
    labelled: pl.DataFrame,
    labels: dict[str, str],
    subtitle: list[str],
) -> alt.TopLevelMixin:
    """Monthly contango against onshore and floating carry, paying windows shaded.

    ``monthly`` holds month and the three value columns named in ``labels`` (column to
    legend name). ``windows`` are shaded; ``labelled`` (a subset) get a year label.
    """
    long = monthly.unpivot(
        index="month", on=list(labels), variable_name="key", value_name="usd"
    ).with_columns(pl.col("key").replace_strict(labels).alias("series"))
    bands = windows.select("start", pl.col("end").dt.offset_by("1mo").alias("end_next"))
    tags = [
        {
            "tag": _year_span(w["start"], w["end"]),
            "mid": (w["start"] + (w["end"] + dt.timedelta(days=31) - w["start"]) / 2).isoformat(),
        }
        for w in labelled.iter_rows(named=True)
    ]
    order = list(labels.values())
    band_layer = (
        alt.Chart(alt.Data(values=_records(bands)))
        .mark_rect(color=BAND)
        .encode(x="start:T", x2="end_next:T")
    )
    tag_layer = (
        alt.Chart(alt.Data(values=tags))
        .mark_text(color=INK_2, fontSize=11, baseline="top")
        .encode(x="mid:T", y=alt.value(4), text="tag:N")
    )
    lines = (
        alt.Chart(alt.Data(values=_records(long)))
        .mark_line(strokeWidth=1.6)
        .encode(
            x=_month_axis(),
            y=alt.Y("usd:Q", title="USD/bbl per month"),
            color=alt.Color(
                "series:N",
                scale=alt.Scale(domain=order, range=[BLUE, ORANGE, AQUA]),
                sort=order,
            ),
        )
    )
    chart = alt.layer(band_layer, _zero_rule(), lines, tag_layer).properties(
        width=WIDTH,
        height=320,
        title=alt.TitleParams(
            "WTI contango vs the cost of carrying a barrel, monthly average", subtitle=subtitle
        ),
    )
    return _style(chart)


def term_structure_chart(
    monthly: pl.DataFrame, roll_clip: float, subtitle: list[str]
) -> alt.TopLevelMixin:
    """Two panels: M1-M4 spread coloured by regime, and the annualised roll yield."""
    data = alt.Data(values=_records(monthly))
    domain = (monthly["month"].min(), monthly["month"].max())
    regimes = ["backwardation", "contango", "flat"]
    spread = (
        alt.Chart(data)
        .mark_bar(width=1.2)
        .encode(
            x=_month_axis(domain),
            y=alt.Y("m1_m4:Q", title="M1 - M4 spread, USD/bbl"),
            color=alt.Color(
                "regime:N", scale=alt.Scale(domain=regimes, range=[BLUE, ORANGE, MUTED])
            ),
        )
        .properties(width=WIDTH, height=200)
    )
    roll = (
        alt.Chart(data)
        .mark_line(strokeWidth=1.4, color=BLUE, clip=True)
        .encode(
            x=_month_axis(domain),
            y=alt.Y(
                "roll_yield_pct:Q",
                title="Roll yield, % a year",
                scale=alt.Scale(domain=[-roll_clip, roll_clip]),
            ),
        )
        .properties(width=WIDTH, height=160)
    )
    chart = alt.vconcat(spread + _zero_rule(), roll + _zero_rule(), spacing=18).properties(
        title=alt.TitleParams("WTI term structure, monthly average", subtitle=subtitle)
    )
    return _style(chart)


def line_with_labels(
    monthly: pl.DataFrame,
    value: str,
    title: str,
    subtitle: list[str],
    y_title: str,
    above: list[dt.date],
    left: list[dt.date] | None = None,
    value_format: str = ".1f",
) -> alt.TopLevelMixin:
    """Single monthly series with a zero rule and selective direct labels.

    Months in ``above`` are labelled above the point, months in ``left`` to its left; the
    last month is always labelled, to the right of the line end.
    """
    left = left or []
    last = monthly["month"][-1]
    line = (
        alt.Chart(alt.Data(values=_records(monthly)))
        .mark_line(strokeWidth=1.6, color=BLUE)
        .encode(x=_month_axis(), y=alt.Y(f"{value}:Q", title=y_title))
    )
    layers: list[alt.Chart] = [_zero_rule(), line]
    placements = (
        (above, {"align": "center", "dy": -12}),
        (left, {"align": "right", "dx": -9}),
        ([last], {"align": "left", "dx": 9}),
    )
    for months, style in placements:
        picked = monthly.filter(pl.col("month").is_in(months)).with_columns(
            pl.col("month").dt.strftime("%b %Y").alias("when")
        )
        if picked.is_empty():
            continue
        marks = alt.Chart(alt.Data(values=_records(picked))).encode(x="month:T", y=f"{value}:Q")
        layers.append(
            marks.mark_point(filled=True, size=50, color=BLUE, stroke=SURFACE, strokeWidth=2)
        )
        layers.append(
            marks.mark_text(color=INK_2, fontSize=11, **style)
            .encode(text="label:N")
            .transform_calculate(
                label=f"datum.when + ': ' + format(datum.{value}, '{value_format}')"
            )
        )
    chart = alt.layer(*layers).properties(
        width=WIDTH, height=280, title=alt.TitleParams(title, subtitle=subtitle)
    )
    return _style(chart)


def save_svg(chart: alt.TopLevelMixin, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    svg = vl_convert.vegalite_to_svg(chart.to_json())
    path.write_text(svg, encoding="utf-8")
    return path
