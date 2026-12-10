"""Inline SVG charts for the dashboard: no library, no external request.

Colors are CSS roles (``var(--series-N)``) defined once in the page's style
block, light and dark, from the dataviz reference palette in its fixed
order (slot 1 blue, 2 orange, 3 aqua, 4 yellow); text stays in the text
inks. One y-axis per chart. Every chart carries its numbers in a
``data-chart`` attribute so the page's small script can draw the hover
readout (textContent only), and every chart has a table view beside it.
"""
from __future__ import annotations

import json
import math
from datetime import date
from html import escape
from typing import Optional, Sequence

W, H = 640, 260
PAD_L, PAD_R, PAD_T, PAD_B = 52, 64, 14, 28


def _ticks(lo: float, hi: float, n: int = 4) -> list[float]:
    if hi <= lo:
        return [lo]
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = min((m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw), default=raw)
    first = math.ceil(lo / step) * step
    out, v = [], first
    while v <= hi + 1e-12:
        out.append(round(v, 10))
        v += step
    return out


def _pct(v: float) -> str:
    return f"{v:+.1%}" if abs(v) >= 0.001 or v == 0 else f"{v:+.2%}"


def _index(v: float) -> str:
    return f"{v:.0f}" if abs(v - round(v)) < 1e-9 else f"{v:.1f}"


def line_chart(title: str, series: Sequence[tuple[str, int, dict[date, float]]], *, fmt: str = "pct",
               area: bool = False, chart_id: str = "c",
               marks: Sequence[tuple[int, date, float, str]] = ()) -> str:
    """``series``: (label, slot 1-8, {day: value}). With ``fmt="pct"`` values
    are fractions (returns, drawdowns), drawn on one axis that always
    includes zero; with ``fmt="index"`` they are index levels, on an axis
    that always includes 100. ``marks``: (slot, day, value, label) points
    drawn as a dot with a label (the Digest's start points), stacked so no
    two labels overlap."""
    base = 100.0 if fmt == "index" else 0.0
    label_of = _index if fmt == "index" else _pct
    series = [(label, slot, dict(sorted(points.items()))) for label, slot, points in series if points]
    if not series:
        return f'<figure class="chart"><figcaption>{escape(title)}</figcaption><p class="muted">no data</p></figure>'
    days = sorted({d for _, _, pts in series for d in pts})
    values = [v for _, _, pts in series for v in pts.values()]
    lo, hi = min(values + [base]), max(values + [base])
    if hi - lo < 1e-9:
        pad = 1.0 if fmt == "index" else 0.01
        hi, lo = hi + pad, lo - pad
    span = hi - lo
    lo, hi = lo - span * 0.06, hi + span * 0.06
    x0, x1, y0, y1 = PAD_L, W - PAD_R, PAD_T, H - PAD_B
    index = {d: i for i, d in enumerate(days)}
    nx = max(len(days) - 1, 1)

    def X(d: date) -> float:
        return x0 + (x1 - x0) * index[d] / nx

    def Y(v: float) -> float:
        return y1 - (y1 - y0) * (v - lo) / (hi - lo)

    parts = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{escape(title)}" preserveAspectRatio="none">']
    for t in _ticks(lo, hi):
        parts.append(f'<line class="grid" x1="{x0}" x2="{x1}" y1="{Y(t):.1f}" y2="{Y(t):.1f}"/>'
                     f'<text class="tick" x="{x0 - 6}" y="{Y(t) + 4:.1f}" text-anchor="end">{escape(label_of(t))}</text>')
    parts.append(f'<line class="axis" x1="{x0}" x2="{x1}" y1="{Y(base):.1f}" y2="{Y(base):.1f}"/>')
    for i in sorted({0, len(days) // 2, len(days) - 1}):
        d = days[i]
        anchor = "start" if i == 0 else "end" if i == len(days) - 1 else "middle"
        parts.append(f'<text class="tick" x="{X(d):.1f}" y="{H - 8}" text-anchor="{anchor}">{d.isoformat()}</text>')
    labels = []
    for label, slot, pts in series:
        path = " ".join(f"{'M' if j == 0 else 'L'}{X(d):.1f},{Y(v):.1f}" for j, (d, v) in enumerate(pts.items()))
        if area:
            first, last = min(pts), max(pts)
            parts.append(f'<path class="area s{slot}" d="{path} L{X(last):.1f},{Y(base):.1f} L{X(first):.1f},{Y(base):.1f} Z"/>')
        parts.append(f'<path class="line s{slot}" d="{path}"/>')
        last_day = max(pts)
        labels.append([Y(pts[last_day]), label, pts[last_day], slot, X(last_day)])
    # direct end labels (<= 4 series), nudged apart so they never collide
    if len(series) <= 4:
        labels.sort()
        for k in range(1, len(labels)):
            labels[k][0] = max(labels[k][0], labels[k - 1][0] + 20)
        for yy, label, value, slot, xx in labels:
            parts.append(f'<circle class="dot s{slot}" cx="{xx:.1f}" cy="{Y(value):.1f}" r="3"/>'
                         f'<text class="endlabel" x="{x1 + 6}" y="{yy + 4:.1f}">{escape(label_of(value))}</text>')
    placed: list[tuple[float, float]] = []
    for slot, d, value, text in sorted(marks, key=lambda m: (m[1], -m[2])):
        if d not in index:
            continue
        cx, cy = X(d), Y(value)
        ty = cy - 10
        while any(abs(cx - px) < 140 and abs(ty - py) < 24 for px, py in placed):
            ty -= 24
        placed.append((cx, ty))
        anchor = "end" if cx > x1 - 130 else "start"
        parts.append(f'<circle class="dot ring s{slot}" cx="{cx:.1f}" cy="{cy:.1f}" r="4"/>'
                     f'<text class="startlabel" x="{cx + (-4 if anchor == "end" else 4):.1f}" y="{ty:.1f}" '
                     f'text-anchor="{anchor}">{escape(text)}</text>')
    parts.append(f'<line class="crosshair" x1="0" x2="0" y1="{y0}" y2="{y1}" visibility="hidden"/>'
                 f'<rect class="hit" x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}"/></svg>')
    data = {"x0": x0, "x1": x1, "w": W, "fmt": fmt, "days": [d.isoformat() for d in days],
            "series": [{"label": label, "slot": slot, "values": [pts.get(d) for d in days]}
                       for label, slot, pts in series]}
    legend = "".join(f'<span class="key"><i class="sw s{slot}"></i>{escape(label)}</span>' for label, slot, _ in series) \
        if len(series) >= 2 else ""
    table = _table(["day"] + [label for label, _, _ in series],
                   [[d.isoformat()] + [("" if pts.get(d) is None else label_of(pts[d])) for _, _, pts in series]
                    for d in days])
    return (f'<figure class="chart" id="{escape(chart_id)}"><figcaption>{escape(title)}</figcaption>'
            f'<div class="legend">{legend}</div>'
            f'<div class="plot" data-chart="{escape(json.dumps(data))}">{"".join(parts)}<div class="tip" hidden></div></div>'
            f'<details><summary>table</summary>{table}</details></figure>')


def histogram(title: str, groups: Sequence[tuple[str, int, Sequence[float]]], *, edges: Sequence[float],
              unit: str = "R") -> str:
    """Counts of values per bin, groups side by side in each bin."""
    groups = [(label, slot, list(vals)) for label, slot, vals in groups]
    if not any(vals for _, _, vals in groups):
        return f'<figure class="chart"><figcaption>{escape(title)}</figcaption><p class="muted">no closed trades</p></figure>'
    bins = list(zip(edges[:-1], edges[1:]))

    def which(v: float) -> int:
        # the end bins hold everything beyond them
        for k, (_, b) in enumerate(bins):
            if v < b:
                return k
        return len(bins) - 1

    counts = [[0] * len(bins) for _ in groups]
    for g, (_, _, vals) in enumerate(groups):
        for v in vals:
            counts[g][which(v)] += 1
    top = max(max(c) for c in counts) or 1
    x0, x1, y0, y1 = PAD_L, W - 16, PAD_T, H - PAD_B
    slot_w = (x1 - x0) / len(bins)
    bar_w = max((slot_w - 6) / len(groups) - 2, 2)
    parts = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{escape(title)}" preserveAspectRatio="none">']
    for t in _ticks(0, top):
        y = y1 - (y1 - y0) * t / top
        parts.append(f'<line class="grid" x1="{x0}" x2="{x1}" y1="{y:.1f}" y2="{y:.1f}"/>'
                     f'<text class="tick" x="{x0 - 6}" y="{y + 4:.1f}" text-anchor="end">{t:g}</text>')
    parts.append(f'<line class="axis" x1="{x0}" x2="{x1}" y1="{y1}" y2="{y1}"/>')
    for k, (a, b) in enumerate(bins):
        left = x0 + k * slot_w + 3
        for g, (label, slot, _) in enumerate(groups):
            n = counts[g][k]
            if n:
                h = (y1 - y0) * n / top
                x = left + g * (bar_w + 2)
                parts.append(f'<path class="bar s{slot}" d="M{x:.1f},{y1} V{y1 - h + 4:.1f} q0,-4 4,-4 '
                             f'H{x + bar_w - 4:.1f} q4,0 4,4 V{y1} Z"><title>{escape(label)}: {n} trades, '
                             f'{a:+g} to {b:+g}{unit}</title></path>')
        if k % max(1, len(bins) // 8) == 0:
            parts.append(f'<text class="tick" x="{left:.1f}" y="{H - 8}">{a:+g}</text>')
    parts.append("</svg>")
    legend = "".join(f'<span class="key"><i class="sw s{slot}"></i>{escape(label)} (n {len(vals)})</span>'
                     for label, slot, vals in groups)
    table = _table(["bin"] + [label for label, _, _ in groups],
                   [[f"{a:+g} to {b:+g}{unit}"] + [str(counts[g][k]) for g in range(len(groups))]
                    for k, (a, b) in enumerate(bins)])
    return (f'<figure class="chart"><figcaption>{escape(title)}</figcaption><div class="legend">{legend}</div>'
            f'<div class="plot">{"".join(parts)}</div><details><summary>table</summary>{table}</details></figure>')


def sparkline(points: dict[date, float], tone: str, *, label: str) -> str:
    """A tile's small trend line: one grey line, no axis, the last point a
    dot whose colour carries the sign (``tone``: up, down or flat). The dot is
    a zero-length round-capped stroke, so it stays round however the tile
    stretches the line. ``label`` is the accessible name (the figures it
    sums up are printed beside it)."""
    pts = [points[d] for d in sorted(points)]
    if len(pts) < 2:
        return ""
    w, h, pad = 300.0, 34.0, 4.0
    lo, hi = min(pts), max(pts)
    span = (hi - lo) or 1.0

    def y(v: float) -> float:
        return h - pad - (h - 2 * pad) * (v - lo) / span

    xs = [w * i / (len(pts) - 1) for i in range(len(pts))]
    line = " ".join(f"{x:.1f},{y(v):.1f}" for x, v in zip(xs, pts))
    ex, ey = xs[-1] - 3, y(pts[-1])
    return (f'<svg class="spark" viewBox="0 0 {w:.0f} {h:.0f}" preserveAspectRatio="none" role="img" '
            f'aria-label="{escape(label)}"><polyline class="sparkline" points="{line}"/>'
            f'<path class="sparkdot {escape(tone)}" d="M{ex:.1f},{ey:.1f} h0"/></svg>')


def ring(fraction: float, text: str, tone: str, *, label: str) -> str:
    """A progress ring: ``fraction`` of the circle drawn in ``tone`` (good for
    goals met, progress for an experiment's way to its decision), ``text`` in
    the middle."""
    r, c = 26.0, 2 * math.pi * 26.0
    f = max(0.0, min(1.0, fraction))
    arc = (f'<circle class="ringarc {escape(tone)}" cx="32" cy="32" r="{r:.0f}" stroke-dasharray="{c * f:.1f} {c:.1f}" '
           f'transform="rotate(-90 32 32)"/>' if f > 0 else "")
    return (f'<svg class="ring" width="64" height="64" viewBox="0 0 64 64" role="img" aria-label="{escape(label)}">'
            f'<circle class="ringbg" cx="32" cy="32" r="{r:.0f}"/>{arc}'
            f'<text x="32" y="37" text-anchor="middle">{escape(text)}</text></svg>')


def _table(head: list[str], rows: list[list[str]]) -> str:
    th = "".join(f"<th>{escape(h)}</th>" for h in head)
    body = "".join("<tr>" + "".join(f"<td>{escape(c)}</td>" for c in row) + "</tr>" for row in rows)
    return f'<div class="scroll"><table class="num"><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>'


def rebase(points: dict[date, float], start: Optional[date] = None) -> dict[date, float]:
    """A value series as returns from its first point on or after ``start``."""
    days = [d for d in sorted(points) if start is None or d >= start]
    if not days or points[days[0]] <= 0:
        return {}
    base = points[days[0]]
    return {d: points[d] / base - 1 for d in days}


def index(points: dict[date, float], start: Optional[date] = None) -> dict[date, float]:
    """A value series as an index: 100 at its first point on or after ``start``."""
    return {d: 100.0 * (1 + r) for d, r in rebase(points, start).items()}


def drawdown(points: dict[date, float]) -> dict[date, float]:
    peak, out = None, {}
    for d in sorted(points):
        v = points[d]
        peak = v if peak is None else max(peak, v)
        out[d] = v / peak - 1 if peak and peak > 0 else 0.0
    return out
