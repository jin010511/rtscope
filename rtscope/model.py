"""Task-set model: parsing, validation and units for RTScope.

Everything inside RTScope is integer microseconds.  Input files may use
milliseconds (``period_ms``) or microseconds (``period_us``); the loader
normalises both to ``*_us`` so the analysis can stay in exact rational
arithmetic (see :mod:`rtscope.rta`).
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

MS = 1_000

#: QNX SDP 8.0: unprivileged threads may use priorities 1..63; only root (or a
#: process holding the PROCMGR_AID_PRIORITY ability) may go up to 254.
QNX_UNPRIVILEGED_MAX_PRIORITY = 63
QNX_MAX_PRIORITY = 254

#: Targets we know how to generate a build for.
TARGETS: dict[str, dict[str, str]] = {
    "qemu-aarch64le": {
        "arch": "aarch64le",
        "qcc_variant": "gcc_ntoaarch64le",
        "label": "QNX 8.0 QEMU aarch64le (virt machine)",
    },
    "rpi5-aarch64le": {
        "arch": "aarch64le",
        "qcc_variant": "gcc_ntoaarch64le",
        "label": "QNX 8.0 Raspberry Pi 5 (aarch64le)",
    },
    "qemu-x86_64": {
        "arch": "x86_64",
        "qcc_variant": "gcc_ntox86_64",
        "label": "QNX 8.0 QEMU x86_64",
    },
    "host-linux": {
        "arch": "host",
        "qcc_variant": "",
        "label": "Host Linux (dry run, POSIX backend)",
    },
}

PERIODIC = "periodic"
BACKGROUND = "background"
ASSIGNMENT_MODES = ("auto", "opa", "rm", "dm", "declared")


class ModelError(ValueError):
    """Raised for a task set that cannot be analysed as written."""

    def __init__(self, message: str, *, where: str | None = None) -> None:
        self.where = where
        super().__init__(f"{where}: {message}" if where else message)


@dataclass(frozen=True)
class Task:
    """One task of the set.

    ``periodic`` tasks are fixed-priority preemptive tasks with a deadline
    relative to release.  ``background`` tasks are best-effort work that is
    budgeted with QNX's sporadic server (SCHED_SPORADIC); they carry no
    deadline guarantee and are only allowed to consume measured idle capacity.
    """

    name: str
    period_us: int
    wcet_us: int
    deadline_us: int
    kind: str = PERIODIC
    priority: int | None = None
    repl_period_us: int | None = None
    budget_us: int | None = None

    @property
    def is_periodic(self) -> bool:
        return self.kind == PERIODIC

    @property
    def is_background(self) -> bool:
        return self.kind == BACKGROUND

    @property
    def utilization(self) -> Fraction:
        """Exact utilisation as a fraction (busy time / period)."""
        if self.is_background:
            # A background task's demand is its budget per replenishment
            # period, not its (meaningless) period.
            assert self.repl_period_us and self.budget_us is not None
            return Fraction(self.budget_us, self.repl_period_us)
        return Fraction(self.wcet_us, self.period_us)

    @property
    def label(self) -> str:
        return f"{self.name} ({self.kind})"


@dataclass
class TaskSet:
    """A named set of tasks plus the configuration it is analysed for."""

    name: str
    tasks: list[Task]
    target: str = "qemu-aarch64le"
    assignment: str = "auto"
    max_priority: int = QNX_UNPRIVILEGED_MAX_PRIORITY
    source: Path | None = None
    warnings: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def periodic(self) -> list[Task]:
        return [t for t in self.tasks if t.is_periodic]

    @property
    def background(self) -> list[Task]:
        return [t for t in self.tasks if t.is_background]

    @property
    def utilization(self) -> Fraction:
        """Exact CPU utilisation of the periodic tasks."""
        return sum((t.utilization for t in self.periodic), Fraction(0))

    @property
    def total_demand(self) -> Fraction:
        """Periodic utilisation plus background budget demand."""
        return sum((t.utilization for t in self.tasks), Fraction(0))

    @property
    def target_label(self) -> str:
        return TARGETS[self.target]["label"]

    def by_name(self, name: str) -> Task:
        for t in self.tasks:
            if t.name == name:
                return t
        raise KeyError(name)

    @property
    def names(self) -> list[str]:
        return [t.name for t in self.tasks]


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------


def _unit_pair(
    table: dict[str, Any],
    stem: str,
    where: str,
    *,
    required: bool,
    default: int | None = None,
) -> int | None:
    """Read ``<stem>_ms`` or ``<stem>_us`` and return microseconds."""
    ms_key, us_key = f"{stem}_ms", f"{stem}_us"
    has_ms, has_us = ms_key in table, us_key in table
    if has_ms and has_us:
        raise ModelError(f"specify only one of {ms_key} / {us_key}", where=where)
    if skey := (ms_key if has_ms else us_key if has_us else None):
        value = table[skey]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ModelError(f"{skey} must be a number, got {value!r}", where=where)
        us_exact = (float(value) * MS) if has_ms else float(value)
        if abs(us_exact - round(us_exact)) > 1e-6:
            raise ModelError(
                f"{skey} must resolve to a whole number of microseconds "
                f"(got {value})",
                where=where,
            )
        if us_exact <= 0:
            raise ModelError(f"{skey} must be > 0", where=where)
        return int(round(us_exact))
    if required:
        raise ModelError(f"missing {ms_key} (or {us_key})", where=where)
    return default


def parse_taskset(data: dict[str, Any], *, source: Path | None = None) -> TaskSet:
    """Build a :class:`TaskSet` from already-parsed TOML data."""
    system = data.get("system", {})
    if not isinstance(system, dict):
        raise ModelError("[system] must be a table", where="system")

    name = str(system.get("name") or (source.stem if source else "taskset"))
    target = str(system.get("target", "qemu-aarch64le"))
    if target not in TARGETS:
        raise ModelError(
            f"unknown target {target!r}; expected one of {', '.join(TARGETS)}",
            where="system.target",
        )
    assignment = str(system.get("assignment", "auto")).lower()
    if assignment not in ASSIGNMENT_MODES:
        raise ModelError(
            f"unknown assignment {assignment!r}; expected one of "
            f"{', '.join(ASSIGNMENT_MODES)}",
            where="system.assignment",
        )
    max_priority = system.get("max_priority", QNX_UNPRIVILEGED_MAX_PRIORITY)
    if not isinstance(max_priority, int) or isinstance(max_priority, bool):
        raise ModelError("max_priority must be an integer", where="system.max_priority")
    if not 1 <= max_priority <= QNX_MAX_PRIORITY:
        raise ModelError(
            f"max_priority must be in 1..{QNX_MAX_PRIORITY} (QNX priority range)",
            where="system.max_priority",
        )

    raw_tasks = data.get("task", [])
    if isinstance(raw_tasks, dict):  # a single [[task]] is still a list in TOML
        raw_tasks = [raw_tasks]
    if not isinstance(raw_tasks, list) or not raw_tasks:
        raise ModelError("at least one [[task]] entry is required", where="task")

    warnings: list[str] = []
    tasks: list[Task] = []
    seen: set[str] = set()

    for index, entry in enumerate(raw_tasks):
        where = f"task[{index}]"
        if not isinstance(entry, dict):
            raise ModelError("task entry must be a table", where=where)
        tname = str(entry.get("name", "")).strip()
        if not tname:
            raise ModelError("missing name", where=where)
        where = f"task[{index}] {tname!r}"
        if tname in seen:
            raise ModelError("duplicate task name", where=where)
        seen.add(tname)

        kind = str(entry.get("kind", entry.get("role", PERIODIC))).lower()
        if kind not in (PERIODIC, BACKGROUND):
            raise ModelError(
                f"unknown kind {kind!r}; expected 'periodic' or 'background'",
                where=where,
            )
        priority = entry.get("priority")
        if priority is not None:
            if isinstance(priority, bool) or not isinstance(priority, int):
                raise ModelError("priority must be an integer", where=where)
            if not 1 <= priority <= max_priority:
                raise ModelError(
                    f"priority {priority} outside 1..{max_priority} "
                    "(QNX unprivileged range unless max_priority is raised)",
                    where=where,
                )

        period_us_raw = _unit_pair(entry, "period", where, required=False)
        wcet_us_raw = _unit_pair(entry, "wcet", where, required=False)
        deadline_us_raw = _unit_pair(entry, "deadline", where, required=False)

        repl_period_us: int | None = None
        budget_us: int | None = None
        if kind == BACKGROUND:
            repl_period_us = _unit_pair(entry, "repl_period", where, required=True) or 0
            budget_us = _unit_pair(entry, "budget", where, required=True) or 0
            if budget_us <= 0:
                raise ModelError("budget must be > 0", where=where)
            if repl_period_us <= 0:
                raise ModelError("repl_period must be > 0", where=where)
            if budget_us >= repl_period_us:
                # QNX: sched_ss_init_budget must be smaller than
                # sched_ss_repl_period, otherwise pthread_attr_setschedparam()
                # rejects the parameters with EINVAL.
                raise ModelError(
                    f"budget ({budget_us} us) must be smaller than repl_period "
                    f"({repl_period_us} us): QNX rejects sched_ss_init_budget >= "
                    "sched_ss_repl_period",
                    where=where,
                )
            for key, given in (
                ("period", period_us_raw),
                ("wcet", wcet_us_raw),
                ("deadline", deadline_us_raw),
            ):
                if given is not None:
                    warnings.append(
                        f"{tname}: {key} ignored for a background task "
                        "(budget/repl_period describe its demand)"
                    )
            period_us, wcet_us, deadline_us = repl_period_us, budget_us, repl_period_us
        else:
            if "budget" in entry or any(k.startswith("budget_") for k in entry) or any(
                k.startswith("repl_period_") for k in entry
            ):
                raise ModelError(
                    "budget/repl_period only apply to kind = \"background\"",
                    where=where,
                )
            if period_us_raw is None:
                raise ModelError("missing period_ms (or period_us)", where=where)
            if wcet_us_raw is None:
                raise ModelError("missing wcet_ms (or wcet_us)", where=where)
            period_us = period_us_raw
            wcet_us = wcet_us_raw
            deadline_us = deadline_us_raw or period_us

        if period_us <= 0:
            raise ModelError("period must be > 0", where=where)
        if wcet_us <= 0:
            raise ModelError("wcet must be > 0", where=where)
        if wcet_us > period_us:
            raise ModelError(
                f"wcet ({wcet_us} us) exceeds period ({period_us} us): the task "
                "cannot be served by a single periodic thread",
                where=where,
            )
        if deadline_us > period_us:
            raise ModelError(
                f"deadline ({deadline_us} us) exceeds period ({period_us} us); "
                "RTScope models one job per period, so a deadline beyond the "
                "next release would require job queueing",
                where=where,
            )
        if deadline_us < wcet_us:
            raise ModelError(
                f"deadline ({deadline_us} us) is smaller than wcet ({wcet_us} us)",
                where=where,
            )

        tasks.append(
            Task(
                name=tname,
                period_us=period_us,
                wcet_us=wcet_us,
                deadline_us=deadline_us,
                kind=kind,
                priority=priority,
                repl_period_us=repl_period_us,
                budget_us=budget_us,
            )
        )

    if not any(t.is_periodic for t in tasks):
        raise ModelError("the set needs at least one periodic task", where="task")

    if assignment == "declared":
        missing = [t.name for t in tasks if t.priority is None]
        if missing:
            raise ModelError(
                "assignment = \"declared\" needs an explicit priority on every "
                f"task; missing: {', '.join(missing)}",
                where="system.assignment",
            )
        declared = [t.priority for t in tasks]
        if len(set(declared)) != len(declared):
            raise ModelError(
                "assignment = \"declared\" needs unique priorities (QNX has one "
                "thread per task and equal priorities would round-robin)",
                where="system.assignment",
            )

    taskset = TaskSet(
        name=name,
        tasks=tasks,
        target=target,
        assignment=assignment,
        max_priority=max_priority,
        source=source,
        warnings=warnings,
        raw=data,
    )
    return taskset


def load_taskset(path: str | Path) -> TaskSet:
    """Load and validate a TOML task-set file."""
    p = Path(path)
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ModelError(f"task-set file not found: {p}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ModelError(f"invalid TOML in {p}: {exc}") from exc
    return parse_taskset(data, source=p)
