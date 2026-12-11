"""Idle-capacity model: how much background work the schedule can absorb.

A ``background`` task in RTScope is deployed with QNX's sporadic server
(``SCHED_SPORADIC``) underneath every control thread.  The question the
analysis has to answer is not "does it finish in time" (it has no deadline) but
"can it ever steal time from a control task".  With a budget of ``B`` per
replenishment period ``P`` it cannot take more than ``B/P`` of the CPU, so the
set is safe as long as the control schedule leaves that much idle capacity.

The idle fraction is computed from the *worst-case* control schedule: every
periodic task released at the same instant (the critical instant for
fixed-priority preemption), simulated exactly over one hyperperiod with
integer microsecond arithmetic.  That is the most pessimistic phasing, so the
capacity it reports is a lower bound on what the target will really have.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass
from fractions import Fraction

from .model import Task, TaskSet

#: Keep the simulation bounded.  A hyperperiod longer than this, or a job count
#: above the job guard, switches to a sampled horizon and says so.
MAX_HORIZON_US = 4_000_000
MAX_JOBS = 400_000
#: Sampled horizon = this many maximum periods when the hyperperiod is too big.
SAMPLE_PERIODS = 50
#: Fraction of idle capacity kept in reserve for interrupts, cache effects and
#: the measurement harness itself.
DEFAULT_RESERVE = Fraction(1, 5)


@dataclass(frozen=True)
class IdleProfile:
    horizon_us: int
    idle_us: int
    busy_us: int
    windows: int
    longest_window_us: int
    method: str  # "hyperperiod" | "sampled"
    jobs: int

    @property
    def idle_fraction(self) -> Fraction:
        return Fraction(self.idle_us, self.horizon_us) if self.horizon_us else Fraction(0)

    @property
    def note(self) -> str:
        if self.method == "hyperperiod":
            return "exact over one hyperperiod from the critical instant"
        return (
            "sampled: the hyperperiod is too large to simulate exactly "
            f"({self.horizon_us / 1e6:.3f} s window from the critical instant)"
        )


def critical_instant_profile(periodic: list[Task], priorities: dict[str, int]) -> IdleProfile:
    """Simulate the worst-case control schedule and measure its idle time."""
    if not periodic:
        raise ValueError("need at least one periodic task")

    from math import gcd

    lcm = 1
    for t in periodic:
        lcm = lcm // gcd(lcm, t.period_us) * t.period_us
    max_period = max(t.period_us for t in periodic)

    # Job count if we simulated the whole hyperperiod.
    est_jobs = sum(lcm // t.period_us for t in periodic)
    if lcm > MAX_HORIZON_US or est_jobs > MAX_JOBS:
        horizon = min(MAX_HORIZON_US, max_period * SAMPLE_PERIODS)
        method = "sampled"
    else:
        horizon = lcm
        method = "hyperperiod"

    # All tasks released at t=0, then every period up to the horizon.
    job_list: list[tuple[int, int, int]] = []  # (release, -priority, seq)
    seq = 0
    for task in periodic:
        release = 0
        while release < horizon:
            job_list.append((release, -priorities[task.name], seq))
            seq += 1
            release += task.period_us
    job_list.sort()

    wcet = {t.name: t.wcet_us for t in periodic}
    by_prio: dict[int, Task] = {priorities[t.name]: t for t in periodic}

    t = 0
    idx = 0
    busy = idle = windows = longest = 0
    remaining: dict[int, int] = {}
    ready: list[tuple[int, int]] = []  # (-priority, seq)

    def add_arrivals(upto: int) -> None:
        nonlocal idx
        while idx < len(job_list) and job_list[idx][0] <= upto:
            release, negprio, jseq = job_list[idx]
            task = by_prio[-negprio]
            remaining[jseq] = wcet[task.name]
            heapq.heappush(ready, (negprio, jseq))
            idx += 1

    while t < horizon:
        add_arrivals(t)
        if not ready:
            next_release = job_list[idx][0] if idx < len(job_list) else horizon
            gap = next_release - t
            if gap <= 0:  # pragma: no cover - defensive
                break
            idle += gap
            windows += 1
            longest = max(longest, gap)
            t += gap
            continue

        negprio, jseq = ready[0]
        next_release = job_list[idx][0] if idx < len(job_list) else horizon
        # Run until the job completes, the next arrival can preempt, or the
        # horizon ends.
        run = min(remaining[jseq], next_release - t, horizon - t)
        if run <= 0:  # pragma: no cover - defensive
            break
        remaining[jseq] -= run
        busy += run
        t += run
        if remaining[jseq] == 0:
            heapq.heappop(ready)

    return IdleProfile(
        horizon_us=horizon,
        idle_us=idle,
        busy_us=busy,
        windows=windows,
        longest_window_us=longest,
        method=method,
        jobs=len(job_list),
    )


@dataclass(frozen=True)
class BackgroundCheck:
    name: str
    demand: Fraction
    capacity: Fraction
    budget_us: int
    recommended_budget_us: int
    repl_period_us: int
    priority: int

    @property
    def fits(self) -> bool:
        return self.demand <= self.capacity

    @property
    def headroom_us(self) -> int:
        return self.recommended_budget_us - self.budget_us

    @property
    def utilization_of_capacity(self) -> float:
        return float(self.demand / self.capacity) if self.capacity else 0.0


def available_utilization(profile: IdleProfile, reserve: Fraction = DEFAULT_RESERVE) -> Fraction:
    """Idle fraction a background class may claim, minus the safety reserve."""
    if profile.idle_fraction <= 0:
        return Fraction(0)
    return profile.idle_fraction * (1 - reserve)


def check_background(
    taskset: TaskSet,
    profile: IdleProfile,
    priorities: dict[str, int],
    reserve: Fraction = DEFAULT_RESERVE,
) -> list[BackgroundCheck]:
    """Compare each background budget against the measured idle capacity."""
    capacity = available_utilization(profile, reserve)
    demand = sum((t.utilization for t in taskset.background), Fraction(0))
    checks: list[BackgroundCheck] = []
    for task in taskset.background:
        assert task.budget_us is not None and task.repl_period_us is not None
        share = capacity * (task.utilization / demand) if demand else capacity
        recommended = int(share * task.repl_period_us)
        recommended = max(0, min(task.repl_period_us - 1, recommended))
        checks.append(
            BackgroundCheck(
                name=task.name,
                demand=task.utilization,
                capacity=capacity,
                budget_us=task.budget_us,
                recommended_budget_us=recommended,
                repl_period_us=task.repl_period_us,
                priority=priorities[task.name],
            )
        )
    return checks
