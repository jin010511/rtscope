"""Report rendering: a self-contained HTML page and a Markdown summary.

No third-party dependencies: the charts are SVG written by hand, the page has
no external assets, so a report can be attached to a submission, opened from a
USB stick, or served from CI artefacts and still renders.
"""

from __future__ import annotations

import html
from datetime import datetime
from typing import Iterable

from . import __version__
from .capacity import BackgroundCheck, IdleProfile
from .measure import Measurement, RunVerdict, TaskStats
from .model import TaskSet
from .rta import AnalysisResult, rate_monotonic_bound

PALETTE = ["#38e1ff", "#ffb454", "#46d39a", "#c792ea", "#ff7ab6", "#9ad0ff", "#ffd166"]
MUTED = "#8b98a5"
GRID = "#1e2836"
PANEL = "#121821"
BG = "#0b0f14"
TEXT = "#e6edf3"
RED = "#ff5d5d"
CYAN = "#38e1ff"

VERDICT_STYLE = {
    "held": ("#46d39a", "MODEL HELD"),
    "outlier": ("#9ad0ff", "BOUND HELD AT P99, ISOLATED OUTLIERS"),
    "over": ("#ffb454", "BOUND EXCEEDED, DEADLINES MET"),
    "miss": ("#ff5d5d", "DEADLINE MISSED"),
}


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _fmt_us(us: int | None) -> str:
    if us is None:
        return "—"
    return f"{us:,}"


def _fmt_ratio(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.0f}%"


# --------------------------------------------------------------------------
# SVG charts
# --------------------------------------------------------------------------


def timeline_svg(
    stats: Iterable[TaskStats],
    measurement: Measurement,
    *,
    width: int = 960,
) -> str:
    """One strip per task: response time per job, with bound and deadline."""
    stats = list(stats)
    if not stats:
        return ""
    left, right, top = 132, 24, 20
    row_h, gap = 74, 30
    plot_w = width - left - right
    height = top + len(stats) * (row_h + gap) + 18
    parts: list[str] = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" role="img" '
        f'aria-label="Response time per job for each task" '
        f'xmlns="http://www.w3.org/2000/svg" class="chart">'
    ]

    for index, st in enumerate(stats):
        samples = measurement.tasks.get(st.name, [])
        if not samples:
            continue
        y0 = top + index * (row_h + gap)
        colour = PALETTE[index % len(PALETTE)]
        t_min = samples[0].release_ns
        span = max(1, samples[-1].release_ns - t_min)
        y_max = max(st.deadline_us, st.max_response_us, st.predicted_wcrt_us or 0) * 1.15
        y_max = max(y_max, 1)

        def sx(ns: int) -> float:
            return left + (ns - t_min) / span * plot_w

        def sy(us: float) -> float:
            return y0 + row_h - (us / y_max) * row_h

        parts.append(
            f'<text x="0" y="{y0 + 18}" class="rowlabel" fill="{TEXT}">{_esc(st.name)}</text>'
        )
        parts.append(
            f'<text x="0" y="{y0 + 34}" class="rowsublabel" fill="{MUTED}">'
            f"prio {st.priority}"
            f" · {st.count} jobs</text>"
        )
        parts.append(
            f'<rect x="{left}" y="{y0}" width="{plot_w}" height="{row_h}" '
            f'fill="{PANEL}" rx="4"/>'
        )
        # horizontal grid at 0 and 50 %
        for frac in (0.0, 0.5):
            y = sy(y_max * frac)
            parts.append(
                f'<line x1="{left}" y1="{y:.1f}" x2="{left + plot_w}" y2="{y:.1f}" '
                f'stroke="{GRID}" stroke-width="1"/>'
            )
        # deadline
        y = sy(st.deadline_us)
        parts.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{left + plot_w}" y2="{y:.1f}" '
            f'stroke="{RED}" stroke-width="1.2" stroke-dasharray="6 4" '
            f'opacity="0.85"/>'
        )
        parts.append(
            f'<text x="{left + plot_w - 4}" y="{y - 5:.1f}" text-anchor="end" '
            f'class="axis" fill="{RED}" opacity="0.9">deadline {_fmt_us(st.deadline_us)} µs</text>'
        )
        # predicted WCRT
        if st.predicted_wcrt_us is not None:
            y = sy(st.predicted_wcrt_us)
            parts.append(
                f'<line x1="{left}" y1="{y:.1f}" x2="{left + plot_w}" y2="{y:.1f}" '
                f'stroke="{CYAN}" stroke-width="1.2" stroke-dasharray="2 3" '
                f'opacity="0.8"/>'
            )
            parts.append(
                f'<text x="{left + 6}" y="{y - 5:.1f}" class="axis" fill="{CYAN}" '
                f'opacity="0.9">WCRT {_fmt_us(st.predicted_wcrt_us)} µs</text>'
            )
        # samples, subsampled to keep the DOM small
        stride = max(1, len(samples) // 700)
        points = []
        for sample in samples[::stride]:
            points.append(f"{sx(sample.release_ns):.1f},{sy(sample.response_ns / 1000):.1f}")
        parts.append(
            f'<polyline points="{" ".join(points)}" fill="none" stroke="{colour}" '
            f'stroke-width="1.1" opacity="0.55"/>'
        )
        # misses highlighted
        for sample in samples[::stride]:
            if sample.miss:
                parts.append(
                    f'<circle cx="{sx(sample.release_ns):.1f}" '
                    f'cy="{sy(sample.response_ns / 1000):.1f}" r="2.6" fill="{RED}"/>'
                )
        # axis labels
        parts.append(
            f'<text x="{left - 6}" y="{y0 + 10}" text-anchor="end" class="axis" '
            f'fill="{MUTED}">{int(y_max)} µs</text>'
        )
        parts.append(
            f'<text x="{left - 6}" y="{y0 + row_h}" text-anchor="end" class="axis" '
            f'fill="{MUTED}">0</text>'
        )

    last = stats[-1]
    samples = measurement.tasks.get(last.name, [])
    if samples:
        t_min = samples[0].release_ns
        span = max(1, samples[-1].release_ns - t_min)
        baseline = top + len(stats) * (row_h + gap) - gap + 24
        for frac in (0.0, 0.5, 1.0):
            x = left + frac * plot_w
            label = t_min / 1e9 + frac * span / 1e9
            parts.append(
                f'<text x="{x:.1f}" y="{baseline}" text-anchor="middle" '
                f'class="axis" fill="{MUTED}">{label - t_min / 1e9:.2f}s</text>'
            )
    parts.append("</svg>")
    return "".join(parts)


def budget_svg(stats: Iterable[TaskStats], *, width: int = 960) -> str:
    """Budget bars: WCET, predicted bound, measured max, deadline per task."""
    stats = list(stats)
    if not stats:
        return ""
    left, right, top = 132, 120, 16
    row_h, gap = 30, 16
    plot_w = width - left - right
    height = top + len(stats) * (row_h + gap) + 10
    parts = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" role="img" '
        f'aria-label="Time budget per task" xmlns="http://www.w3.org/2000/svg" '
        f'class="chart">'
    ]
    for index, st in enumerate(stats):
        y = top + index * (row_h + gap)
        scale = max(st.deadline_us, st.max_response_us, 1)
        colour = PALETTE[index % len(PALETTE)]

        def w(us: float) -> float:
            return max(1.0, us / scale * plot_w)

        parts.append(
            f'<text x="0" y="{y + 19}" class="rowlabel" fill="{TEXT}">{_esc(st.name)}</text>'
        )
        parts.append(
            f'<rect x="{left}" y="{y + 6}" width="{plot_w}" height="16" '
            f'fill="{PANEL}" rx="3"/>'
        )
        # WCET
        parts.append(
            f'<rect x="{left}" y="{y + 6}" width="{w(st.task.wcet_us):.1f}" height="16" '
            f'fill="{colour}" opacity="0.35" rx="3"/>'
        )
        # predicted interference
        if st.predicted_wcrt_us:
            parts.append(
                f'<rect x="{left + w(st.task.wcet_us):.1f}" y="{y + 6}" '
                f'width="{max(0.0, w(st.predicted_wcrt_us) - w(st.task.wcet_us)):.1f}" '
                f'height="16" fill="{colour}" opacity="0.75" rx="3"/>'
            )
        # measured max marker
        x = left + w(st.max_response_us)
        parts.append(
            f'<line x1="{x:.1f}" y1="{y + 2}" x2="{x:.1f}" y2="{y + 26}" '
            f'stroke="{TEXT}" stroke-width="2"/>'
        )
        # deadline marker
        xd = left + w(st.deadline_us)
        parts.append(
            f'<line x1="{xd:.1f}" y1="{y}" x2="{xd:.1f}" y2="{y + 28}" '
            f'stroke="{RED}" stroke-width="1.4" stroke-dasharray="4 3"/>'
        )
        parts.append(
            f'<text x="{left + plot_w + 8}" y="{y + 18}" class="axis" fill="{MUTED}">'
            f"{_fmt_us(st.max_response_us)} / {_fmt_us(st.deadline_us)} µs</text>"
        )
    parts.append("</svg>")
    return "".join(parts)


def histogram_svg(stats: Iterable[TaskStats], measurement: Measurement, *, width: int = 960) -> str:
    """Dispatch jitter distribution across all measured jobs."""
    values: list[int] = []
    for st in stats:
        for sample in measurement.tasks.get(st.name, []):
            values.append(sample.dispatch_ns // 1000)
    if not values:
        return ""
    lo, hi = min(values), max(values)
    if hi == lo:
        hi = lo + 1
    bins = 48
    counts = [0] * bins
    for v in values:
        idx = min(bins - 1, int((v - lo) / (hi - lo) * bins))
        counts[idx] += 1
    peak = max(counts) or 1
    left, right, top, plot_h = 48, 24, 16, 160
    plot_w = width - left - right
    bar_w = plot_w / bins
    parts = [
        f'<svg viewBox="0 0 {width} {top + plot_h + 46}" width="100%" role="img" '
        f'aria-label="Dispatch jitter histogram" '
        f'xmlns="http://www.w3.org/2000/svg" class="chart">'
    ]
    for index, count in enumerate(counts):
        h = count / peak * plot_h
        x = left + index * bar_w
        parts.append(
            f'<rect x="{x:.1f}" y="{top + plot_h - h:.1f}" width="{max(0.6, bar_w - 1):.1f}" '
            f'height="{h:.1f}" fill="{CYAN}" opacity="{0.35 + 0.5 * count / peak:.2f}"/>'
        )
    parts.append(
        f'<line x1="{left}" y1="{top + plot_h}" x2="{left + plot_w}" '
        f'y2="{top + plot_h}" stroke="{GRID}"/>'
    )
    for frac, label in ((0.0, lo), (0.5, (lo + hi) // 2), (1.0, hi)):
        x = left + frac * plot_w
        parts.append(
            f'<text x="{x:.1f}" y="{top + plot_h + 18}" text-anchor="middle" '
            f'class="axis" fill="{MUTED}">{label} µs</text>'
        )
    parts.append(
        f'<text x="{left}" y="{top + plot_h + 38}" class="axis" fill="{MUTED}">'
        f"dispatch jitter = when the thread woke up, relative to the scheduled release "
        f"({len(values):,} jobs)</text>"
    )
    parts.append("</svg>")
    return "".join(parts)


# --------------------------------------------------------------------------
# HTML
# --------------------------------------------------------------------------


def render_html(
    taskset: TaskSet,
    analysis: AnalysisResult,
    measurement: Measurement,
    stats: list[TaskStats],
    run_verdict: RunVerdict,
    *,
    profile: IdleProfile | None = None,
    background: list[BackgroundCheck] | None = None,
    generated_at: datetime | None = None,
) -> str:
    generated_at = generated_at or datetime.now().astimezone()
    colour, banner = VERDICT_STYLE[run_verdict.level]
    total_jobs = sum(s.count for s in stats)
    rt_ok = measurement.meta.get("rt_priority", "true") != "false"
    worst = max(stats, key=lambda s: s.bound_ratio or 0) if stats else None

    chips = [
        ("target", taskset.target_label),
        ("backend", measurement.backend),
        ("CPUs", str(measurement.cpu_count or "—")),
        ("real-time priority", "yes" if rt_ok else "NO"),
        ("jobs", f"{total_jobs:,}"),
        ("assignment", analysis.assignment.upper()),
    ]
    chip_html = "".join(
        f'<span class="chip"><b>{_esc(k)}</b>{_esc(v)}</span>' for k, v in chips
    )

    rows = []
    for st in stats:
        vcolour = {"ok": "#46d39a", "over": "#ffb454", "miss": RED}[st.verdict]
        label = {"ok": "MET", "over": "OVER BOUND", "miss": "MISSED"}[st.verdict]
        rows.append(
            "<tr>"
            f"<td class='name'>{_esc(st.name)}</td>"
            f"<td>{st.priority}</td>"
            f"<td>{_fmt_us(st.task.period_us)}</td>"
            f"<td>{_fmt_us(st.task.wcet_us)}</td>"
            f"<td>{_fmt_us(st.deadline_us)}</td>"
            f"<td class='pred'>{_fmt_us(st.predicted_wcrt_us)}</td>"
            f"<td>{_fmt_us(st.max_response_us)}</td>"
            f"<td>{_fmt_us(st.p99_response_us)}</td>"
            f"<td>{_fmt_us(st.mean_response_us)}</td>"
            f"<td>{_fmt_ratio(st.bound_ratio)}</td>"
            f"<td>{_fmt_us(st.max_abs_dispatch_us)}</td>"
            f"<td>{st.misses}</td>"
            f"<td><span class='pill' style='color:{vcolour};border-color:{vcolour}'>{label}</span></td>"
            "</tr>"
        )

    bg_rows = []
    for check in background or []:
        ok = check.fits
        bg_rows.append(
            "<tr>"
            f"<td class='name'>{_esc(check.name)}</td>"
            f"<td>{check.priority}</td>"
            f"<td>{_fmt_us(check.repl_period_us)}</td>"
            f"<td>{_fmt_us(check.budget_us)}</td>"
            f"<td>{float(check.demand) * 100:.1f}%</td>"
            f"<td>{_fmt_us(check.recommended_budget_us)}</td>"
            f"<td><span class='pill' style='color:{'#46d39a' if ok else RED};"
            f"border-color:{'#46d39a' if ok else RED}'>"
            f"{'FITS' if ok else 'OVER CAPACITY'}</span></td>"
            "</tr>"
        )
    bg_section = ""
    if bg_rows:
        assert profile is not None
        bg_section = f"""
    <section>
      <h2>Background class (SCHED_SPORADIC)</h2>
      <p class="lead">Background work may only consume idle CPU. The capacity
      below is the idle fraction of the <em>worst-case</em> control schedule
      ({profile.method}, {_fmt_us(profile.horizon_us)} µs window, longest idle
      window {_fmt_us(profile.longest_window_us)} µs), minus a 20% reserve for
      interrupts and the harness itself.</p>
      <table>
        <thead><tr><th>task</th><th>prio</th><th>repl period µs</th>
        <th>budget µs</th><th>demand</th><th>max safe budget</th><th>verdict</th></tr></thead>
        <tbody>{''.join(bg_rows)}</tbody>
      </table>
      <p class="note">Idle capacity available to the background class:
      {float(profile.idle_fraction) * 100:.1f}% of the CPU, of which
      {float(background[0].capacity) * 100:.1f}% is offered after the reserve.</p>
    </section>"""

    warnings = "".join(f"<li>{_esc(w)}</li>" for w in analysis.warnings)
    warn_section = f'<section class="warn"><h2>Warnings</h2><ul>{warnings}</ul></section>' if warnings else ""

    rt_note = "" if rt_ok else """
      <div class="callout amber">
        <b>The host refused SCHED_FIFO.</b> These numbers were taken under the
        host's fair scheduler, so the jitter floor is the host's, not QNX's.
        Run the same harness in the QNX 8.0 image (or with CAP_SYS_NICE) to see
        what a real fixed-priority dispatcher does with the same task set.
      </div>"""

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>RTScope — {_esc(taskset.name)} — predicted vs measured</title>
<style>
  :root {{ color-scheme: dark; }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; background: {BG}; color: {TEXT};
    font: 15px/1.55 ui-sans-serif, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
    -webkit-font-smoothing: antialiased;
  }}
  .wrap {{ max-width: 1040px; margin: 0 auto; padding: 40px 28px 64px; }}
  header {{ display: flex; align-items: flex-start; justify-content: space-between; gap: 24px;
           border-bottom: 1px solid {GRID}; padding-bottom: 20px; margin-bottom: 28px; }}
  .brand {{ display: flex; gap: 12px; align-items: center; font-weight: 650; letter-spacing: .02em; }}
  .brand .mark {{ width: 30px; height: 30px; }}
  h1 {{ font-size: 26px; margin: 0 0 4px; letter-spacing: -.01em; }}
  .sub {{ color: {MUTED}; font-size: 13px; }}
  .chips {{ display: flex; flex-wrap: wrap; gap: 8px; margin: 18px 0 26px; }}
  .chip {{ background: {PANEL}; border: 1px solid {GRID}; border-radius: 999px;
           padding: 5px 12px; font-size: 12px; color: {TEXT}; }}
  .chip b {{ color: {MUTED}; font-weight: 500; margin-right: 6px; }}
  .verdict {{ border: 1px solid {colour}; background: linear-gradient(180deg, {colour}18, {colour}06);
              border-radius: 14px; padding: 20px 22px; margin-bottom: 26px; }}
  .verdict .tag {{ color: {colour}; font-weight: 700; letter-spacing: .14em; font-size: 12px; }}
  .verdict h2 {{ margin: 6px 0 8px; font-size: 22px; }}
  .verdict p {{ margin: 0; color: #cfd8e3; max-width: 70ch; }}
  .kpis {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 30px; }}
  .kpi {{ background: {PANEL}; border: 1px solid {GRID}; border-radius: 12px; padding: 14px 16px; }}
  .kpi .label {{ color: {MUTED}; font-size: 11px; letter-spacing: .1em; text-transform: uppercase; }}
  .kpi .value {{ font-size: 22px; font-weight: 650; margin-top: 4px;
                 font-variant-numeric: tabular-nums; }}
  .kpi .hint {{ color: {MUTED}; font-size: 11px; margin-top: 2px; }}
  section {{ margin: 34px 0; }}
  h2 {{ font-size: 16px; letter-spacing: .01em; margin: 0 0 10px; }}
  .lead {{ color: #c6d0db; margin: 0 0 14px; max-width: 78ch; }}
  .note {{ color: {MUTED}; font-size: 12.5px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px;
           font-variant-numeric: tabular-nums; }}
  th {{ text-align: right; color: {MUTED}; font-weight: 500; font-size: 11px;
        letter-spacing: .08em; text-transform: uppercase; padding: 8px 8px;
        border-bottom: 1px solid {GRID}; white-space: nowrap; }}
  th:first-child, td:first-child {{ text-align: left; }}
  td {{ text-align: right; padding: 9px 8px; border-bottom: 1px solid #141b24; }}
  td.name {{ font-weight: 600; }}
  td.pred {{ color: {CYAN}; }}
  .pill {{ border: 1px solid; border-radius: 999px; padding: 2px 8px;
           font-size: 10.5px; letter-spacing: .08em; font-weight: 650; }}
  .chart {{ display: block; margin: 6px 0 2px; }}
  .rowlabel {{ font-size: 12px; font-weight: 600; }}
  .rowsublabel {{ font-size: 10.5px; }}
  .axis {{ font-size: 10px; }}
  .callout {{ border-radius: 12px; padding: 14px 16px; margin: 18px 0;
              font-size: 13.5px; border: 1px solid; }}
  .callout.amber {{ border-color: #6b4c12; background: #1f1709; color: #f0d9b0; }}
  .warn ul {{ margin: 0; padding-left: 20px; color: #f0d9b0; }}
  footer {{ margin-top: 46px; padding-top: 18px; border-top: 1px solid {GRID};
            color: {MUTED}; font-size: 12px; }}
  code {{ background: #0f151d; border: 1px solid {GRID}; border-radius: 5px;
          padding: 1px 5px; font-size: 12px; }}
  @media (max-width: 720px) {{
    .kpis {{ grid-template-columns: repeat(2, 1fr); }}
    table {{ font-size: 12px; }}
  }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <div class="brand">
        <svg class="mark" viewBox="0 0 32 32" fill="none" xmlns="http://www.w3.org/2000/svg">
          <rect x="1" y="1" width="30" height="30" rx="8" stroke="{CYAN}" stroke-width="1.4" opacity=".55"/>
          <path d="M4 20 L9 20 L11 11 L14 24 L17 16 L20 19 L28 19" stroke="{CYAN}" stroke-width="1.8"
                stroke-linejoin="round" stroke-linecap="round"/>
        </svg>
        RTScope
      </div>
      <h1>{_esc(taskset.name)}</h1>
      <div class="sub">Predicted worst-case response times vs measured jitter —
        {_esc(generated_at.strftime("%Y-%m-%d %H:%M %Z"))}</div>
    </div>
  </header>

  <div class="chips">{chip_html}</div>

  <div class="verdict">
    <div class="tag">{banner}</div>
    <h2>{_esc(run_verdict.headline)}</h2>
    <p>{_esc(run_verdict.detail)}</p>
  </div>
  {rt_note}

  <div class="kpis">
    <div class="kpi"><div class="label">Utilisation</div>
      <div class="value">{float(analysis.utilization) * 100:.1f}%</div>
      <div class="hint">RM bound {rate_monotonic_bound(len(taskset.periodic)) * 100:.1f}%</div></div>
    <div class="kpi"><div class="label">Worst bound ratio</div>
      <div class="value">{_fmt_ratio(worst.bound_ratio if worst else None)}</div>
      <div class="hint">{_esc(worst.name) if worst else "—"}</div></div>
    <div class="kpi"><div class="label">Max dispatch jitter</div>
      <div class="value">{_fmt_us(max((s.max_abs_dispatch_us for s in stats), default=0))} µs</div>
      <div class="hint">wake-up vs scheduled release</div></div>
    <div class="kpi"><div class="label">Deadline misses</div>
      <div class="value">{sum(s.misses for s in stats)}</div>
      <div class="hint">of {total_jobs:,} jobs</div></div>
  </div>

  <section>
    <h2>Predicted vs measured</h2>
    <p class="lead">The analysis predicts a worst-case response time per task
    (dashed cyan). The harness measures what actually happened on
    <code>{_esc(measurement.backend)}</code>. Anything above the bound is
    overhead the model deliberately excludes — the gap is the useful number.</p>
    <table>
      <thead><tr>
        <th>task</th><th>prio</th><th>T µs</th><th>C µs</th><th>D µs</th>
        <th>WCRT µs</th><th>max µs</th><th>p99 µs</th><th>mean µs</th>
        <th>of bound</th><th>|jitter| µs</th><th>miss</th><th>verdict</th>
      </tr></thead>
      <tbody>{''.join(rows)}</tbody>
    </table>
  </section>

  <section>
    <h2>Response time per job</h2>
    <p class="lead">Each point is one job: how long it took from its scheduled
    release to completion. A flat line near <code>C</code> means the scheduler
    is delivering; spikes are interference from higher-priority work or from
    the operating system.</p>
    {budget_svg(stats)}
    {timeline_svg(stats, measurement)}
  </section>

  <section>
    <h2>Dispatch jitter</h2>
    <p class="lead">How late each thread woke up relative to its scheduled
    release. This is the part of real-time behaviour the response-time bound
    cannot see, and the number that changes most between a general-purpose OS
    and QNX's fixed-priority dispatcher.</p>
    {histogram_svg(stats, measurement)}
  </section>

  {bg_section}
  {warn_section}

  <footer>
    Generated by RTScope {_esc(__version__)} ·
    {_esc(measurement.source.name if measurement.source else "measurement")} ·
    {_esc(taskset.source.name if taskset.source else "task set")} ·
    {measurement.total_samples:,} samples
    <br>
    Method: exact fixed-priority response-time analysis (integer µs,
    D ≤ T, independent tasks, no blocking); measurement via
    {_esc(measurement.backend)}. QNX connection: the generated project builds
    with <code>qcc -Vgcc_ntoaarch64le</code> against QNX SDP 8.0 and releases
    each job from a kernel timer pulse.
  </footer>
</div>
</body>
</html>
"""


def render_markdown(
    taskset: TaskSet,
    analysis: AnalysisResult,
    measurement: Measurement,
    stats: list[TaskStats],
    run_verdict: RunVerdict,
) -> str:
    lines = [
        f"# RTScope report — {taskset.name}",
        "",
        f"- Target: {taskset.target_label}",
        f"- Backend: `{measurement.backend}`, {measurement.cpu_count or '?'} CPUs",
        f"- Utilisation: {float(analysis.utilization) * 100:.1f}% "
        f"(RM bound {rate_monotonic_bound(len(taskset.periodic)) * 100:.1f}%)",
        f"- Priority assignment: {analysis.assignment.upper()}",
        f"- Verdict: **{run_verdict.headline}** — {run_verdict.detail}",
        "",
        "| task | prio | T µs | C µs | D µs | WCRT µs | max µs | p99 µs | of bound | misses | verdict |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for st in stats:
        lines.append(
            f"| {st.name} | {st.priority} | {st.task.period_us:,} | "
            f"{st.task.wcet_us:,} | {st.deadline_us:,} | "
            f"{st.predicted_wcrt_us if st.predicted_wcrt_us is not None else '—'} | "
            f"{st.max_response_us:,} | {st.p99_response_us:,} | "
            f"{_fmt_ratio(st.bound_ratio)} | {st.misses} | {st.verdict} |"
        )
    if analysis.warnings:
        lines += ["", "## Warnings", ""] + [f"- {w}" for w in analysis.warnings]
    lines += ["", f"_{measurement.total_samples:,} samples, RTScope {__version__}_", ""]
    return "\n".join(lines)
