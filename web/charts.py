"""Server-side geometry for the dashboard's activity chart (rendered as inline SVG)."""

from __future__ import annotations

from dataclasses import dataclass

from web.queries import Day

# stacked from the baseline up; colours live in the stylesheet (.series-<key>)
SERIES = [
    ("automatic", "Aprovadas automaticamente"),
    ("reviewed", "Decididas por uma pessoa"),
    ("waiting", "Por rever"),
]


@dataclass(frozen=True)
class Segment:
    key: str
    path: str


@dataclass(frozen=True)
class Column:
    day: Day
    x: float
    slot: float
    segments: list[Segment]
    label: str | None


@dataclass(frozen=True)
class Tick:
    value: int
    y: float


@dataclass(frozen=True)
class ActivityChart:
    width: int
    height: int
    left: int
    baseline: float
    columns: list[Column]
    ticks: list[Tick]
    empty: bool


def _nice_step(top: int, max_ticks: int = 4) -> int:
    for step in (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000):
        if top / step <= max_ticks:
            return step
    return 10_000


def _bar(x: float, y: float, w: float, h: float, round_top: bool) -> str:
    """A column segment: square at the bottom, 4px rounded top when it ends the stack."""
    r = min(4.0, w / 2, h) if round_top else 0.0
    if r <= 0:
        return f"M{x:.1f},{y + h:.1f}V{y:.1f}H{x + w:.1f}V{y + h:.1f}Z"
    return (
        f"M{x:.1f},{y + h:.1f}V{y + r:.1f}Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f}"
        f"H{x + w - r:.1f}Q{x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f}V{y + h:.1f}Z"
    )


def activity_chart(days: list[Day], width: int = 720, height: int = 200) -> ActivityChart:
    left, top_pad, bottom_pad = 32, 8, 24
    plot_h = height - top_pad - bottom_pad
    baseline = top_pad + plot_h
    totals = [sum(getattr(d, key) for key, _ in SERIES) for d in days]
    peak = max(totals, default=0)
    step = _nice_step(max(peak, 1))
    axis_top = max(step, -(-peak // step) * step)
    scale = plot_h / axis_top
    ticks = [Tick(v, baseline - v * scale) for v in range(0, axis_top + 1, step)]

    slot = (width - left) / max(len(days), 1)
    bar_w = min(16.0, slot * 0.62)
    gap = 2.0  # surface gap between stacked segments
    columns = []
    for index, day in enumerate(days):
        x = left + index * slot + (slot - bar_w) / 2
        y = baseline  # bottom of the next segment
        segments = []
        stacked = [(key, getattr(day, key)) for key, _ in SERIES if getattr(day, key)]
        for position, (key, value) in enumerate(stacked):
            h = value * scale
            last = position == len(stacked) - 1
            # the gap is taken from the top of every segment but the last
            drawn = h if last else h - gap
            if drawn > 0.5:
                segments.append(Segment(key, _bar(x, y - drawn, bar_w, drawn, last)))
            y -= h
        final_day = len(days) - 1
        weekly = index % 7 == 0 and final_day - index >= 4  # keep clear of the last label
        label = day.day.strftime("%d/%m") if weekly or index == final_day else None
        columns.append(Column(day, left + index * slot, slot, segments, label))
    return ActivityChart(width, height, left, baseline, columns, ticks, empty=peak == 0)
