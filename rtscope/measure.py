"""Reading and summarising measurement CSV files produced by the harness."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

from .model import Task, TaskSet

REQUIRED_COLUMNS = (
    "task",
    "seq",
    "release_ns",
    "start_ns",
    "end_ns",
    "response_ns",
    "dispatch_ns",
    "deadline_ns",
    "miss",
)


class MeasurementError(ValueError):
    pass


@dataclass(frozen=True)
class Sample:
    release_ns: int
    start_ns: int
    end_ns: int
    response_ns: int
    dispatch_ns: int
    deadline_ns: int
    miss: bool


@dataclass
class Measurement:
    tasks: dict[str, list[Sample]]
    meta: dict[str, str] = field(default_factory=dict)
    source: Path | None = None

    @property
    def total_samples(self) -> int:
        return sum(len(s) for s in self.tasks.values())

    @property
    def backend(self) -> str:
        return self.meta.get("backend", "unknown")

    @property
    def cpu_count(self) -> int | None:
        raw = self.meta.get("cpu_count")
        try:
            return int(raw) if raw is not None else None
        except ValueError:
            return None

    @property
    def jobs_per_task(self) -> int:
        raw = self.meta.get("jobs_per_task", "0")
        try:
            return int(raw)
        except ValueError:
            return 0


def load_measurement(path: str | Path) -> Measurement:
    """Parse a harness CSV (``#`` metadata lines followed by a header row)."""
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise MeasurementError(f"measurement file not found: {p}") from exc
    except UnicodeDecodeError as exc:
        raise MeasurementError(f"{p} is not UTF-8 text") from exc

    meta: dict[str, str] = {}
    rows: list[dict[str, str]] = []
    header: list[str] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            body = line.lstrip("#").strip()
            if "=" in body:
                key, _, value = body.partition("=")
                meta[key.strip()] = value.strip()
            continue
        if header is None:
            header = [c.strip() for c in line.split(",")]
            missing = [c for c in REQUIRED_COLUMNS if c not in header]
            if missing:
                raise MeasurementError(
                    f"{p}: missing column(s) {', '.join(missing)}; is this an "
                    "RTScope harness CSV?"
                )
            continue
        values = next(csv.reader([line]))
        rows.append(dict(zip(header, values)))

    if header is None:
        raise MeasurementError(f"{p}: no CSV header found")
    if not rows:
        raise MeasurementError(f"{p}: no samples (the run produced no jobs)")

    tasks: dict[str, list[Sample]] = {}
    for row in rows:
        try:
            sample = Sample(
                release_ns=int(row["release_ns"]),
                start_ns=int(row["start_ns"]),
                end_ns=int(row["end_ns"]),
                response_ns=int(row["response_ns"]),
                dispatch_ns=int(row["dispatch_ns"]),
                deadline_ns=int(row["deadline_ns"]),
                miss=row["miss"].strip() not in ("0", ""),
            )
        except (KeyError, ValueError) as exc:
            raise MeasurementError(f"{p}: bad row {row!r} ({exc})") from exc
        tasks.setdefault(row["task"], []).append(sample)

    for name, samples in tasks.items():
        samples.sort(key=lambda s: s.release_ns)
        del name

    return Measurement(tasks=tasks, meta=meta, source=p)


def percentile(values: list[int], q: float) -> int:
    """Nearest-rank percentile (no interpolation, no statistics dependency)."""
    if not values:
        return 0
    ordered = sorted(values)
    if q <= 0:
        return ordered[0]
    if q >= 100:
        return ordered[-1]
    rank = max(1, min(len(ordered), int(-(-q * len(ordered) // 100))))
    return ordered[rank - 1]


@dataclass
class TaskStats:
    name: str
    task: Task
    priority: int
    predicted_wcrt_us: int | None
    count: int
    deadline_us: int
    max_response_us: int
    p99_response_us: int
    mean_response_us: int
    max_dispatch_us: int
    min_dispatch_us: int
    max_abs_dispatch_us: int
    max_period_error_us: int
    misses: int

    @property
    def bound_ratio(self) -> float | None:
        if not self.predicted_wcrt_us:
            return None
        return self.max_response_us / self.predicted_wcrt_us

    @property
    def overhead_us(self) -> int | None:
        if self.predicted_wcrt_us is None:
            return None
        return self.max_response_us - self.predicted_wcrt_us

    @property
    def verdict(self) -> str:
        if self.misses:
            return "miss"
        if self.predicted_wcrt_us is not None and self.max_response_us > self.predicted_wcrt_us:
            return "over"
        return "ok"

    @property
    def deadline_margin_us(self) -> int:
        return self.deadline_us - self.max_response_us


def task_stats(
    measurement: Measurement,
    taskset: TaskSet,
    predicted: dict[str, int | None],
    priorities: dict[str, int] | None = None,
) -> list[TaskStats]:
    """Summarise every measured task, in task-set order."""
    out: list[TaskStats] = []
    for task in taskset.periodic:
        samples = measurement.tasks.get(task.name, [])
        if not samples:
            continue
        responses = [s.response_ns // 1000 for s in samples]
        dispatches = [s.dispatch_ns // 1000 for s in samples]
        period_errors: list[int] = []
        for a, b in zip(samples, samples[1:]):
            actual = (b.start_ns - a.start_ns) // 1000
            period_errors.append(actual - task.period_us)
        out.append(
            TaskStats(
                name=task.name,
                task=task,
                priority=(priorities or {}).get(
                    task.name, task.priority if task.priority is not None else 0
                ),
                predicted_wcrt_us=predicted.get(task.name),
                count=len(samples),
                deadline_us=task.deadline_us,
                max_response_us=max(responses),
                p99_response_us=percentile(responses, 99),
                mean_response_us=sum(responses) // len(responses),
                max_dispatch_us=max(dispatches),
                min_dispatch_us=min(dispatches),
                max_abs_dispatch_us=max(abs(d) for d in dispatches),
                max_period_error_us=max((abs(e) for e in period_errors), default=0),
                misses=sum(1 for s in samples if s.miss),
            )
        )
    return out


@dataclass
class RunVerdict:
    level: str  # "held" | "outlier" | "over" | "miss"
    headline: str
    detail: str


def verdict(stats: list[TaskStats], measurement: Measurement) -> RunVerdict:
    misses = sum(s.misses for s in stats)
    over = [s for s in stats if s.verdict == "over"]
    systematic = [
        s for s in over if s.predicted_wcrt_us and s.p99_response_us > s.predicted_wcrt_us
    ]
    if misses:
        worst = max(stats, key=lambda s: s.max_response_us / max(1, s.deadline_us))
        return RunVerdict(
            level="miss",
            headline=f"{misses} deadline miss{'es' if misses != 1 else ''}",
            detail=(
                f"{worst.name} reached {worst.max_response_us} us against a "
                f"{worst.deadline_us} us deadline. Either the task set is "
                f"overloaded for this target, or the overhead the analysis did "
                f"not model (interrupts, cache, dispatch) is larger than the "
                f"slack you left."
            ),
        )
    if systematic:
        worst = max(systematic, key=lambda s: s.bound_ratio or 0)
        pct = (worst.bound_ratio or 0) * 100
        return RunVerdict(
            level="over",
            headline=f"bound exceeded on {len(systematic)} task(s), no misses",
            detail=(
                f"{worst.name} needed {worst.max_response_us} us at its worst "
                f"where the model predicted {worst.predicted_wcrt_us} us "
                f"({pct:.0f}% of the bound), and still met its "
                f"{worst.deadline_us} us deadline with "
                f"{worst.deadline_margin_us} us to spare. That gap is the "
                f"overhead the analysis leaves out by design."
            ),
        )
    if over:
        worst = max(over, key=lambda s: s.bound_ratio or 0)
        outliers = sum(
            1
            for s in stats
            for sample in measurement.tasks.get(s.name, [])
            if s.predicted_wcrt_us and sample.response_ns // 1000 > s.predicted_wcrt_us
        )
        return RunVerdict(
            level="outlier",
            headline="model held at p99, isolated outliers",
            detail=(
                f"Every task's 99th percentile response stayed inside its "
                f"predicted bound; {outliers} job(s) of "
                f"{sum(s.count for s in stats):,} went over, with {worst.name} "
                f"peaking at {worst.max_response_us} us against "
                f"{worst.predicted_wcrt_us} us predicted and a "
                f"{worst.deadline_us} us deadline. On a non-real-time host "
                f"those spikes are the operating system, not the task set."
            ),
        )
    return RunVerdict(
        level="held",
        headline="model held",
        detail=(
            f"Every measured response time stayed inside its predicted bound "
            f"across {sum(s.count for s in stats)} jobs on "
            f"{measurement.backend}."
        ),
    )
