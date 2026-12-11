"""Exact fixed-priority response-time analysis for QNX 8.0 task sets.

Model
-----
* One thread per task, ``SCHED_FIFO``, fixed priority (QNX default for
  control threads: highest ready priority runs until it blocks or is
  preempted by a higher one).
* Independent tasks, no blocking, no release jitter, no context-switch or
  interrupt overhead charged to the analysis.  Those costs are exactly what
  the measurement half of RTScope quantifies on the target, so the report can
  show the gap between the bound and reality instead of hiding it.
* Deadlines are constrained (``D <= T``), which the loader enforces: a
  periodic release model with one job outstanding cannot honour a later
  deadline without queueing, which RTScope does not pretend to analyse.

The recurrence is the classical worst-case response time (WCRT) fixed point::

    R_i = C_i + sum_{j in hp(i)} ceil(R_i / T_j) * C_j

evaluated with ``fractions.Fraction``-free integer arithmetic over
microseconds, so the result is exact rather than float-approximated.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from math import gcd

from .model import BACKGROUND, Task, TaskSet

MAX_ITERATIONS = 10_000


class AnalysisError(RuntimeError):
    """Raised when a task set cannot be analysed (e.g. no feasible order)."""


def ceil_div(a: int, b: int) -> int:
    """Integer ceiling division for positive operands."""
    return -(-a // b)


def response_time(task: Task, higher: list[Task]) -> int | None:
    """Worst-case response time of ``task`` given its higher-priority set.

    Returns the least fixed point in microseconds, or ``None`` when the task
    cannot meet its deadline (the iteration passed ``D_i``) or does not
    converge (overloaded set).
    """
    r = task.wcet_us
    for _ in range(MAX_ITERATIONS):
        if r > task.deadline_us:
            return None
        interference = sum(ceil_div(r, h.period_us) * h.wcet_us for h in higher)
        nxt = task.wcet_us + interference
        if nxt == r:
            return r
        if nxt > task.deadline_us:
            return None
        if nxt < r:  # pragma: no cover - monotone by construction
            raise AssertionError("response-time recurrence is not monotone")
        r = nxt
    return None


def utilization(tasks: list[Task]) -> Fraction:
    return sum((t.utilization for t in tasks), Fraction(0))


def rate_monotonic_bound(n: int) -> float:
    """Liu & Layland least upper bound for ``n`` tasks: n * (2^(1/n) - 1)."""
    if n <= 0:
        return 0.0
    return n * (2.0 ** (1.0 / n) - 1.0)


def hyperperiod(periodic: list[Task]) -> int:
    """Least common multiple of the periods, in microseconds."""
    h = 1
    for t in periodic:
        h = h // gcd(h, t.period_us) * t.period_us
    return h


@dataclass(frozen=True)
class TaskResult:
    name: str
    priority: int
    deadline_us: int
    wcrt_us: int | None
    slack_us: int | None

    @property
    def met(self) -> bool:
        return self.wcrt_us is not None

    @property
    def slack_ratio(self) -> float:
        if self.slack_us is None:
            return 0.0
        return self.slack_us / self.deadline_us if self.deadline_us else 0.0


@dataclass
class AnalysisResult:
    taskset: TaskSet
    priorities: dict[str, int]
    results: dict[str, TaskResult]
    utilization: Fraction
    hyperperiod_us: int
    assignment: str
    feasible: bool
    warnings: list[str]
    note: str = ""

    @property
    def worst_task(self) -> TaskResult | None:
        met = [r for r in self.results.values() if r.met]
        if not met:
            return None
        return min(met, key=lambda r: r.slack_us if r.slack_us is not None else -1)

    def priority_of(self, name: str) -> int:
        return self.priorities[name]


# --------------------------------------------------------------------------
# Priority assignment
# --------------------------------------------------------------------------


def _rank(tasks: list[Task], key) -> list[Task]:
    """Order tasks from highest to lowest priority."""
    return sorted(tasks, key=key)


def assign_rate_monotonic(tasks: list[Task]) -> list[Task]:
    """Shortest period first; ties broken by deadline, then name."""
    return _rank(tasks, key=lambda t: (t.period_us, t.deadline_us, t.name))


def assign_deadline_monotonic(tasks: list[Task]) -> list[Task]:
    """Shortest deadline first; ties broken by period, then name."""
    return _rank(tasks, key=lambda t: (t.deadline_us, t.period_us, t.name))


def assign_audsley(tasks: list[Task]) -> list[Task] | None:
    """Audsley's optimal priority assignment (OPA), lowest priority first.

    At each level every still-unassigned task is tested as if it sat at that
    level, which means every *other* unassigned task ends up above it.  For
    independent fixed-priority preemptive tasks the feasibility test depends
    only on the higher-priority set, so the first task that passes can be
    fixed at the level without losing feasibility.  Returns tasks ordered
    highest priority first, or ``None`` when no order can satisfy every
    deadline.
    """
    remaining = list(tasks)
    order: list[Task] = []  # index 0 is the lowest priority level
    while remaining:
        chosen: Task | None = None
        for candidate in sorted(remaining, key=lambda t: (t.deadline_us, t.period_us, t.name)):
            higher = [t for t in remaining if t is not candidate]
            if response_time(candidate, higher) is not None:
                chosen = candidate
                break
        if chosen is None:
            return None
        order.append(chosen)
        remaining.remove(chosen)
    return list(reversed(order))


def _priorities_from_order(order: list[Task], top: int) -> dict[str, int]:
    """Assign descending QNX priorities to a highest-first ordered list."""
    if len(order) > top:
        raise AnalysisError(
            f"{len(order)} tasks do not fit under priority {top}; raise max_priority"
        )
    return {t.name: top - i for i, t in enumerate(order)}


def analyse(taskset: TaskSet, *, assignment: str | None = None) -> AnalysisResult:
    """Assign priorities and compute WCRT for every periodic task."""
    mode = (assignment or taskset.assignment).lower()
    if mode == "auto":
        return _analyse_auto(taskset)
    periodic = taskset.periodic
    warnings = list(taskset.warnings)

    # Background tasks always sit below every periodic task: their whole point
    # is that they may only run in slack.  That also keeps the sporadic
    # server's high priority inside the range the analysis reserved for it.
    background = taskset.background
    # Leave one priority level per background task underneath the periodic
    # band, so the sporadic server can never outrank a control thread.
    top = taskset.max_priority - len(background)
    if top < len(periodic):
        raise AnalysisError(
            f"{len(periodic)} periodic + {len(background)} background tasks do "
            f"not fit in priorities 1..{taskset.max_priority}"
        )

    if mode == "declared":
        ordered = sorted(periodic, key=lambda t: -(t.priority or 0))
        priorities = {t.name: int(t.priority or 0) for t in taskset.tasks}
        lowest_periodic = min(priorities[t.name] for t in periodic)
        for task in background:
            if priorities[task.name] >= lowest_periodic:
                warnings.append(
                    f"{task.name}: background task at priority "
                    f"{priorities[task.name]} is not below every periodic task "
                    f"(lowest periodic priority is {lowest_periodic})"
                )
    elif mode == "rm":
        ordered = assign_rate_monotonic(periodic)
        priorities = _priorities_from_order(ordered, top)
    elif mode == "dm":
        ordered = assign_deadline_monotonic(periodic)
        priorities = _priorities_from_order(ordered, top)
    elif mode == "opa":
        ordered_opa = assign_audsley(periodic)
        if ordered_opa is None:
            # OPA proves no order exists; fall back to rate monotonic so the
            # report can still show which task misses and by how much.
            ordered = assign_rate_monotonic(periodic)
            priorities = _priorities_from_order(ordered, top)
            warnings.append(
                "no fixed-priority order can meet every deadline (Audsley OPA); "
                "showing rate-monotonic order to expose the overload"
            )
        else:
            ordered = ordered_opa
            priorities = _priorities_from_order(ordered, top)
    else:  # pragma: no cover - guarded by the loader
        raise AnalysisError(f"unknown assignment mode {mode!r}")

    if mode != "declared":
        lowest_periodic = min(priorities[t.name] for t in periodic)
        for offset, task in enumerate(background):
            priorities[task.name] = max(1, lowest_periodic - 1 - offset)

    results: dict[str, TaskResult] = {}
    for task in ordered:
        higher = [h for h in ordered if priorities[h.name] > priorities[task.name]]
        wcrt = response_time(task, higher)
        results[task.name] = TaskResult(
            name=task.name,
            priority=priorities[task.name],
            deadline_us=task.deadline_us,
            wcrt_us=wcrt,
            slack_us=None if wcrt is None else task.deadline_us - wcrt,
        )

    u = utilization(periodic)
    feasible = all(r.met for r in results.values()) and u <= 1
    if u > 1:
        warnings.append(
            f"periodic utilisation {float(u):.3f} exceeds 1.0: the set is not "
            "schedulable on one core at any priority order"
        )
    return AnalysisResult(
        taskset=taskset,
        priorities=priorities,
        results=results,
        utilization=u,
        hyperperiod_us=hyperperiod(periodic),
        assignment=mode,
        feasible=feasible,
        warnings=warnings,
    )


def _analysis_score(result: AnalysisResult) -> tuple[int, int]:
    """Feasible tasks first, then the largest minimum slack wins."""
    met = [r for r in result.results.values() if r.met]
    return (len(met), min((r.slack_us or 0 for r in met), default=-1))


def _analyse_auto(taskset: TaskSet) -> AnalysisResult:
    """Try OPA, DM and RM and keep the one with the most slack to spare.

    Audsley's OPA is optimal for *feasibility*, not for response times: it can
    return an order that meets every deadline only just, while rate monotonic
    would have left milliseconds of slack.  A real-time engineer wants the
    order that is robust, and when the set is infeasible the order that fails
    the fewest tasks.  OPA wins ties, because if several orders are equally
    robust the optimal-by-construction one is the least surprising.
    """
    best: AnalysisResult | None = None
    for mode in ("opa", "dm", "rm"):
        try:
            candidate = analyse(taskset, assignment=mode)
        except AnalysisError:
            continue
        if best is None or _analysis_score(candidate) > _analysis_score(best):
            best = candidate
    if best is None:  # pragma: no cover - analyse() only raises on bad config
        raise AnalysisError("no assignment could be evaluated")
    best.note = (
        f"auto: kept {best.assignment.upper()} "
        f"({_analysis_score(best)[0]}/{len(taskset.periodic)} deadlines met, "
        f"min slack {_analysis_score(best)[1]} us)"
    )
    return best


def compare_assignments(taskset: TaskSet) -> dict[str, bool]:
    """Which assignment strategies make the set feasible (for reporting)."""
    out: dict[str, bool] = {}
    for mode in ("rm", "dm", "opa"):
        try:
            out[mode] = analyse(taskset, assignment=mode).feasible
        except AnalysisError:
            out[mode] = False
    return out
