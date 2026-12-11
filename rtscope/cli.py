"""Command-line interface for RTScope."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from . import __version__, ansi
from .capacity import DEFAULT_RESERVE, check_background, critical_instant_profile
from .generate import START_DELAY_MS, analysis_json, generate
from .measure import MeasurementError, load_measurement, task_stats, verdict
from .model import TARGETS, ModelError, TaskSet, load_taskset
from .rta import AnalysisError, AnalysisResult, analyse, compare_assignments, rate_monotonic_bound
from .report import render_html, render_markdown

BANNER = f"RTScope {__version__}"


# --------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------


def _paint(text: str, colour: str | None, enabled: bool, *, bold: bool = False) -> str:
    return ansi.paint(text, colour, enabled, bold=bold)


def _num(value: int | None) -> str:
    return "—" if value is None else f"{value:,}"


def _context(path: str, assignment: str | None):
    taskset = load_taskset(path)
    analysis = analyse(taskset, assignment=assignment)
    profile = critical_instant_profile(taskset.periodic, analysis.priorities)
    checks = check_background(taskset, profile, analysis.priorities)
    return taskset, analysis, profile, checks


def _print_header(taskset: TaskSet, enabled: bool) -> None:
    print()
    print(_paint(BANNER, "cyan", enabled, bold=True) +
          _paint(f"  ·  {taskset.name}", "white", enabled, bold=True))
    print(_paint(f"target     {taskset.target_label}", "grey", enabled))


def _print_analysis(
    taskset: TaskSet,
    analysis: AnalysisResult,
    profile,
    checks,
    enabled: bool,
    *,
    compare: bool = True,
) -> None:
    rows = []
    for task in taskset.periodic:
        result = analysis.results[task.name]
        if result.met:
            colour, label = "green", "MET"
        else:
            colour, label = "red", "MISS"
        rows.append(
            [
                task.name,
                str(result.priority),
                _num(task.period_us),
                _num(task.wcet_us),
                _num(task.deadline_us),
                _num(result.wcrt_us),
                _num(result.slack_us),
                f"{float(task.utilization) * 100:.1f}%",
                _paint(label, colour, enabled, bold=True),
            ]
        )
    print()
    print(
        ansi.table(
            ["task", "prio", "T µs", "C µs", "D µs", "WCRT µs", "slack µs", "util", "verify"],
            rows,
            aligns="lrrrrrrrr",
            enabled=enabled,
        )
    )

    headroom = 1.0 - float(analysis.utilization)
    print(
        f"\nutilisation {ansi.bar(float(analysis.utilization), 24, enabled)}"
        f"   RM bound {rate_monotonic_bound(len(taskset.periodic)) * 100:.1f}%"
        f"   hyperperiod {_num(analysis.hyperperiod_us)} µs"
        f"   headroom {headroom * 100:.1f}%"
    )
    mode_label = {
        "opa": "Audsley OPA (optimal)",
        "rm": "rate monotonic",
        "dm": "deadline monotonic",
        "declared": "as declared",
    }[analysis.assignment]
    line = f"assignment {mode_label}"
    if compare:
        modes = compare_assignments(taskset)
        parts = []
        for mode in ("rm", "dm", "opa"):
            ok = modes[mode]
            parts.append(
                f"{mode.upper()} {_paint('feasible' if ok else 'fails', 'green' if ok else 'red', enabled)}"
            )
        line += "   ·   " + "  ·  ".join(parts)
        if not modes["rm"] and modes["opa"]:
            line += _paint("\n           rate monotonic would miss a deadline; "
                           "OPA finds an order that works", "amber", enabled)
    print(line)

    if checks:
        print()
        for check in checks:
            cap = float(check.capacity) * 100
            dem = float(check.demand) * 100
            good = check.fits
            colour = "green" if good else "red"
            print(
                f"background {check.name:<14} prio {check.priority:<3} "
                f"budget {_num(check.budget_us)} µs / {_num(check.repl_period_us)} µs "
                f"({dem:.1f}% of CPU)   idle capacity {cap:.1f}%   "
                + _paint("FITS" if good else "OVER CAPACITY", colour, enabled, bold=True)
                + f"   max safe budget {_num(check.recommended_budget_us)} µs"
            )
        print(
            f"           idle model: {profile.note}; longest idle window "
            f"{_num(profile.longest_window_us)} µs (worst-case background latency)"
        )

    for warning in analysis.warnings:
        print(_paint(f"warning    {warning}", "amber", enabled))

    if not analysis.feasible:
        broken = [r for r in analysis.results.values() if not r.met]
        print()
        for result in broken:
            task = taskset.by_name(result.name)
            print(
                _paint(
                    f"infeasible {result.name}: no response time within "
                    f"{_num(result.deadline_us)} µs while {task.wcet_us:,} µs of "
                    f"work is due every {task.period_us:,} µs",
                    "red",
                    enabled,
                )
            )
        print(
            _paint(
                "           fix: lengthen a period, cut a WCET, move work to the "
                "background class, or split the set across cores",
                "grey",
                enabled,
            )
        )
    else:
        worst = analysis.worst_task
        if worst:
            print(
                _paint(
                    f"verdict    schedulable — tightest task {worst.name} keeps "
                    f"{_num(worst.slack_us)} µs of slack ({worst.slack_ratio * 100:.0f}% of its deadline)",
                    "green",
                    enabled,
                )
            )
    print()


def _write_analysis(path: str, taskset, analysis, profile, checks) -> None:
    payload = analysis_json(taskset, analysis, profile, checks)
    Path(path).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------
# analyze
# --------------------------------------------------------------------------


def cmd_analyze(args) -> int:
    enabled = ansi.colour_enabled(no_color=args.no_color)
    try:
        taskset, analysis, profile, checks = _context(args.taskset, args.assign)
    except (ModelError, AnalysisError) as exc:
        print(f"rtscope: {exc}", file=sys.stderr)
        return 2
    _print_header(taskset, enabled)
    _print_analysis(taskset, analysis, profile, checks, enabled, compare=not args.no_compare)
    if args.json:
        _write_analysis(args.json, taskset, analysis, profile, checks)
        print(_paint(f"wrote {args.json}", "grey", enabled))
    return 0 if analysis.feasible else 1


# --------------------------------------------------------------------------
# gen
# --------------------------------------------------------------------------


def cmd_gen(args) -> int:
    enabled = ansi.colour_enabled(no_color=args.no_color)
    try:
        taskset, analysis, profile, checks = _context(args.taskset, args.assign)
    except (ModelError, AnalysisError) as exc:
        print(f"rtscope: {exc}", file=sys.stderr)
        return 2

    outdir = Path(args.output)
    if outdir.exists() and any(outdir.iterdir()) and not args.force:
        print(
            f"rtscope: {outdir} is not empty; pass --force to overwrite the "
            "generated files",
            file=sys.stderr,
        )
        return 2

    project = generate(
        taskset,
        analysis,
        outdir,
        jobs=args.jobs,
        start_delay_ms=args.start_delay_ms,
        profile=profile,
        checks=checks,
    )
    print()
    print(_paint(BANNER, "cyan", enabled, bold=True) +
          _paint(f"  ·  generating {taskset.name} → {outdir}", "white", enabled, bold=True))
    for path in sorted(project.files):
        rel = path.relative_to(outdir)
        print(f"  {_paint('+', 'green', enabled)} {rel}")
    variant = TARGETS[taskset.target]["qcc_variant"]
    print()
    print("next:")
    print(f"  cd {outdir}")
    print("  make run-host              # host dry run (POSIX backend)")
    print(f"  make qnx                   # qcc -V{variant} against QNX SDP 8.0")
    print("  sh scripts/run-on-qnx-qemu.sh   # boot QEMU, copy in, measure")
    print()
    return 0


# --------------------------------------------------------------------------
# report
# --------------------------------------------------------------------------


def cmd_report(args) -> int:
    enabled = ansi.colour_enabled(no_color=args.no_color)
    try:
        taskset, analysis, profile, checks = _context(args.taskset, args.assign)
        measurement = load_measurement(args.csv)
    except (ModelError, AnalysisError, MeasurementError) as exc:
        print(f"rtscope: {exc}", file=sys.stderr)
        return 2

    stats = task_stats(
        measurement,
        taskset,
        {name: r.wcrt_us for name, r in analysis.results.items()},
        analysis.priorities,
    )
    if not stats:
        print(
            "rtscope: the measurement contains no task from the task set "
            f"({', '.join(measurement.tasks)})",
            file=sys.stderr,
        )
        return 2
    run_verdict = verdict(stats, measurement)

    html_path = Path(args.output)
    html_path.parent.mkdir(parents=True, exist_ok=True)
    html_path.write_text(
        render_html(
            taskset,
            analysis,
            measurement,
            stats,
            run_verdict,
            profile=profile,
            background=checks,
            generated_at=datetime.now().astimezone(),
        ),
        encoding="utf-8",
    )
    if args.markdown:
        Path(args.markdown).write_text(
            render_markdown(taskset, analysis, measurement, stats, run_verdict),
            encoding="utf-8",
        )

    _print_header(taskset, enabled)
    _print_measurement(stats, run_verdict, measurement, enabled)
    print()
    print(f"report     {_paint(str(html_path), 'cyan', enabled)}")
    if args.markdown:
        print(f"summary    {args.markdown}")
    if args.print_md and args.markdown:
        print()
        print(Path(args.markdown).read_text(encoding="utf-8"))
    print()
    return 0


def _print_measurement(stats, run_verdict, measurement, enabled: bool) -> None:
    rows = []
    for st in stats:
        colour = {"ok": "green", "over": "amber", "miss": "red"}[st.verdict]
        label = {"ok": "MET", "over": "OVER", "miss": "MISSED"}[st.verdict]
        rows.append(
            [
                st.name,
                str(st.priority),
                _num(st.predicted_wcrt_us),
                _num(st.max_response_us),
                _num(st.p99_response_us),
                f"{(st.bound_ratio or 0) * 100:.0f}%",
                _num(st.max_abs_dispatch_us),
                str(st.misses),
                _paint(label, colour, enabled, bold=True),
            ]
        )
    print()
    print(
        ansi.table(
            ["task", "prio", "WCRT µs", "max µs", "p99 µs", "of bound", "|jitter| µs", "miss", "verify"],
            rows,
            aligns="lrrrrrrrr",
            enabled=enabled,
        )
    )
    level = {"held": "ok", "outlier": "ok", "over": "over", "miss": "miss"}[
        run_verdict.level
    ]
    print()
    print(ansi.badge(run_verdict.headline.upper(), level, enabled))
    print(f"           {run_verdict.detail}")
    if measurement.meta.get("rt_priority", "true") == "false":
        print(
            _paint(
                "note       SCHED_FIFO was refused on this host, so the jitter "
                "floor is the host scheduler's, not QNX's",
                "amber",
                enabled,
            )
        )


# --------------------------------------------------------------------------
# run (host end-to-end)
# --------------------------------------------------------------------------


def find_compiler(explicit: str | None = None) -> list[str] | None:
    """A host C compiler command, preferring an explicit choice, then cc/gcc/clang.

    Falls back to the ``ziglang`` wheel's bundled ``zig cc`` when the machine
    has no system compiler (that is how RTScope's own CI container builds the
    harness).
    """
    candidates = []
    if explicit:
        candidates.append(explicit)
    if env_cc := __import__("os").environ.get("RTSCOPE_CC"):
        candidates.append(env_cc)
    candidates += ["cc", "gcc", "clang"]
    for candidate in candidates:
        found = shutil.which(candidate)
        if found:
            return [found]
    try:
        import ziglang

        zig = Path(ziglang.__file__).parent / "zig"
        if zig.exists():
            return [str(zig), "cc"]
    except Exception:
        pass
    return None


def cmd_run(args) -> int:
    enabled = ansi.colour_enabled(no_color=args.no_color)
    try:
        taskset, analysis, profile, checks = _context(args.taskset, args.assign)
    except (ModelError, AnalysisError) as exc:
        print(f"rtscope: {exc}", file=sys.stderr)
        return 2

    compiler = find_compiler(args.cc)
    if compiler is None:
        print(
            "rtscope: no C compiler found. Install gcc/clang, or set "
            "RTSCOPE_CC. The generated project can also be built with "
            "`make host` once a compiler is available.",
            file=sys.stderr,
        )
        return 3

    outdir = Path(args.out)
    project_dir = outdir / "project"
    if project_dir.exists() and args.force:
        shutil.rmtree(project_dir)
    outdir.mkdir(parents=True, exist_ok=True)

    print()
    print(_paint(BANNER, "cyan", enabled, bold=True) +
          _paint(f"  ·  {taskset.name}  ·  {taskset.target_label}", "white", enabled, bold=True))
    print()

    started = time.time()

    def step(index: int, total: int, label: str, detail: str) -> None:
        print(
            f"{_paint(f'[{index}/{total}]', 'grey', enabled)} "
            f"{_paint(label, 'white', enabled, bold=True):<22} {detail}"
        )

    step(1, 4, "analyse", f"U = {float(analysis.utilization) * 100:.1f}%  ·  "
                          f"{analysis.assignment.upper()}  ·  "
                          + _paint("schedulable", "green" if analysis.feasible else "red", enabled))

    project = generate(
        taskset,
        analysis,
        project_dir,
        jobs=args.jobs,
        start_delay_ms=args.start_delay_ms,
        profile=profile,
        checks=checks,
    )
    step(2, 4, "generate", f"{len(project.files)} files in {project_dir}")

    binary = project.root / "build" / "rtscope-harness-host"
    cmd = compiler + [
        "-O2",
        "-std=gnu11",
        "-Wall",
        "-Wextra",
        "-pthread",
        "-D_GNU_SOURCE",
        "-o",
        str(binary),
        str(project.root / "src/rt_platform.c"),
        str(project.root / "src/rt_harness.c"),
        str(project.root / "src/rtscope_work.c"),
        str(project.root / "src/rtscope_config.c"),
    ]
    build = subprocess.run(cmd, capture_output=True, text=True)
    if build.returncode != 0:
        step(3, 4, "build", _paint("failed", "red", enabled))
        print(build.stdout)
        print(build.stderr)
        print(f"\ncommand: {' '.join(cmd)}", file=sys.stderr)
        return 3
    step(3, 4, "build", f"{Path(compiler[0]).name}  ·  0 warnings  ·  "
                        f"{binary.relative_to(outdir)}")

    csv_path = outdir / "measure.csv"
    meta_path = outdir / "measure.json"
    duration = args.duration
    jobs_cap = int(duration * 1_000_000 / min(t.period_us for t in taskset.periodic)) + 4
    run_cmd = [
        str(binary),
        "-c",
        str(csv_path),
        "-m",
        str(meta_path),
        "-j",
        str(jobs_cap),
        "-d",
        str(duration),
    ]
    if args.quiet:
        run_cmd.append("-q")
    harness = subprocess.run(run_cmd, capture_output=True, text=True)
    if harness.returncode not in (0, 5):
        step(4, 4, "measure", _paint("failed", "red", enabled))
        print(harness.stderr)
        return 4
    if harness.stdout and not args.quiet:
        print()
        print(harness.stdout.rstrip())
        print()
    try:
        measurement = load_measurement(csv_path)
    except MeasurementError as exc:
        print(f"rtscope: {exc}", file=sys.stderr)
        return 4

    stats = task_stats(
        measurement,
        taskset,
        {name: r.wcrt_us for name, r in analysis.results.items()},
        analysis.priorities,
    )
    run_verdict = verdict(stats, measurement)
    step(4, 4, "measure", f"{measurement.total_samples:,} jobs in "
                          f"{time.time() - started:.1f}s  ·  backend {measurement.backend}")

    report_path = outdir / "report.html"
    report_path.write_text(
        render_html(
            taskset,
            analysis,
            measurement,
            stats,
            run_verdict,
            profile=profile,
            background=checks,
            generated_at=datetime.now().astimezone(),
        ),
        encoding="utf-8",
    )
    md_path = outdir / "report.md"
    md_path.write_text(
        render_markdown(taskset, analysis, measurement, stats, run_verdict), encoding="utf-8"
    )

    _print_measurement(stats, run_verdict, measurement, enabled)
    print()
    print(f"report     {_paint(str(report_path), 'cyan', enabled, bold=True)}")
    print(f"measure    {csv_path}")
    print(f"project    {project_dir}   (make qnx / scripts/run-on-qnx-qemu.sh)")
    print()
    return 0


# --------------------------------------------------------------------------
# parser
# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rtscope",
        description="Predict, generate and measure a QNX 8.0 real-time task set.",
    )
    parser.add_argument("--version", action="version", version=f"RTScope {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("taskset", help="task-set TOML file")
        p.add_argument("--assign", choices=["opa", "rm", "dm", "declared"],
                       help="priority assignment (overrides the task set)")
        p.add_argument("--no-color", action="store_true", help="disable ANSI colour")

    p_analyse = sub.add_parser("analyze", help="response-time analysis of a task set")
    common(p_analyse)
    p_analyse.add_argument("--json", help="write the analysis as JSON")
    p_analyse.add_argument("--no-compare", action="store_true",
                           help="skip the RM/DM/OPA comparison")
    p_analyse.set_defaults(func=cmd_analyze)

    p_gen = sub.add_parser("gen", help="generate a buildable QNX 8.0 project")
    common(p_gen)
    p_gen.add_argument("-o", "--output", required=True, help="output directory")
    p_gen.add_argument("--jobs", type=int, default=2000, help="jobs per task (default 2000)")
    p_gen.add_argument("--start-delay-ms", type=int, default=START_DELAY_MS,
                       help="delay before the first release (default 500)")
    p_gen.add_argument("--force", action="store_true", help="overwrite a non-empty directory")
    p_gen.set_defaults(func=cmd_gen)

    p_report = sub.add_parser("report", help="compare a measurement with the analysis")
    common(p_report)
    p_report.add_argument("csv", help="harness CSV (or 'measure.csv' from `rtscope run`)")
    p_report.add_argument("-o", "--output", default="rtscope-report.html",
                          help="HTML report path")
    p_report.add_argument("--markdown", help="also write a Markdown summary")
    p_report.add_argument("--print-md", action="store_true", help="print the Markdown summary")
    p_report.set_defaults(func=cmd_report)

    p_run = sub.add_parser("run", help="analyse, generate, build and measure on this host")
    common(p_run)
    p_run.add_argument("--out", default="rtscope-run", help="artefact directory")
    p_run.add_argument("--duration", type=float, default=2.0,
                       help="measurement seconds (default 2.0)")
    p_run.add_argument("--jobs", type=int, default=20000, help="job cap per task")
    p_run.add_argument("--start-delay-ms", type=int, default=START_DELAY_MS)
    p_run.add_argument("--cc", help="host C compiler command")
    p_run.add_argument("--force", action="store_true", help="regenerate the project directory")
    p_run.add_argument("--quiet", action="store_true", help="hide the harness summary")
    p_run.set_defaults(func=cmd_run)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except BrokenPipeError:  # pragma: no cover - piping into head
        return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
