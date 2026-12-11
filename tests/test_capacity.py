"""Idle-capacity model and the SCHED_SPORADIC budget check."""

from __future__ import annotations

from fractions import Fraction

import pytest

from rtscope.capacity import (
    available_utilization,
    check_background,
    critical_instant_profile,
)
from rtscope.model import Task, parse_taskset


def task(name, period, wcet, deadline=None, prio=None):
    return Task(name=name, period_us=period, wcet_us=wcet, deadline_us=deadline or period,
                priority=prio)


def test_single_task_idle_window():
    profile = critical_instant_profile([task("a", 1000, 400)], {"a": 10})
    assert profile.horizon_us == 1000
    assert profile.busy_us == 400
    assert profile.idle_us == 600
    assert profile.longest_window_us == 600
    assert profile.windows == 1
    assert profile.idle_fraction == Fraction(3, 5)
    assert profile.method == "hyperperiod"


def test_two_tasks_hyperperiod_and_idle():
    tasks = [task("a", 1000, 400), task("b", 2000, 300)]
    profile = critical_instant_profile(tasks, {"a": 10, "b": 9})
    assert profile.horizon_us == 2000
    assert profile.busy_us == 800 + 300
    assert profile.idle_us == 900
    assert profile.idle_fraction == Fraction(9, 20)
    assert profile.windows == 2
    assert profile.longest_window_us == 600


def test_busy_plus_idle_covers_the_horizon():
    tasks = [task("a", 3000, 500), task("b", 5000, 900), task("c", 6000, 1200)]
    prios = {"a": 30, "b": 29, "c": 28}
    profile = critical_instant_profile(tasks, prios)
    assert profile.busy_us + profile.idle_us == profile.horizon_us


def test_preemption_is_modelled():
    """A long low-priority job must be split by the high-priority releases."""
    tasks = [task("fast", 1000, 100), task("slow", 5000, 1500)]
    profile = critical_instant_profile(tasks, {"fast": 20, "slow": 19})
    # 5 fast jobs (500 us) + 1500 us slow job inside a 5 ms hyperperiod; the
    # slow job is preempted every millisecond and the longest idle gap is
    # between 2.1 ms and 3.0 ms.
    assert profile.busy_us == 2000
    assert profile.idle_us == 3000
    assert profile.longest_window_us == 900
    assert profile.windows == 4


def test_oversized_hyperperiod_switches_to_sampled():
    tasks = [task("a", 1_000_000, 1000), task("b", 999_999, 1000)]
    profile = critical_instant_profile(tasks, {"a": 10, "b": 9})
    assert profile.method == "sampled"
    assert profile.horizon_us <= 4_000_000
    assert "sampled" in profile.note


def test_available_utilization_reserves_headroom():
    profile = critical_instant_profile([task("a", 1000, 500)], {"a": 1})
    assert available_utilization(profile) == Fraction(1, 2) * Fraction(4, 5)
    assert available_utilization(profile, Fraction(0)) == Fraction(1, 2)


def _taskset(budget_us: int):
    return parse_taskset(
        {
            "system": {"name": "t", "assignment": "dm"},
            "task": [
                {"name": "a", "period_ms": 1, "wcet_us": 500},
                {"name": "log", "kind": "background", "repl_period_ms": 10,
                 "budget_us": budget_us},
            ],
        }
    )


def test_background_budget_that_fits():
    ts = _taskset(2000)
    from rtscope.rta import analyse

    analysis = analyse(ts)
    profile = critical_instant_profile(ts.periodic, analysis.priorities)
    checks = check_background(ts, profile, analysis.priorities)
    assert len(checks) == 1
    check = checks[0]
    assert check.fits
    assert float(check.capacity) == pytest.approx(0.5 * 0.8)
    # 0.5 idle * 0.8 reserve * 10 ms replenishment period
    assert check.recommended_budget_us == 4000
    assert check.headroom_us == 2000


def test_background_budget_over_capacity():
    ts = _taskset(9000)
    from rtscope.rta import analyse

    analysis = analyse(ts)
    profile = critical_instant_profile(ts.periodic, analysis.priorities)
    checks = check_background(ts, profile, analysis.priorities)
    assert not checks[0].fits
    assert checks[0].headroom_us < 0


def test_recommendation_stays_below_replenishment_period():
    ts = parse_taskset(
        {
            "system": {"name": "t"},
            "task": [
                {"name": "a", "period_ms": 10, "wcet_us": 100},
                {"name": "log", "kind": "background", "repl_period_ms": 1,
                 "budget_us": 500},
            ],
        }
    )
    from rtscope.rta import analyse

    analysis = analyse(ts)
    profile = critical_instant_profile(ts.periodic, analysis.priorities)
    check = check_background(ts, profile, analysis.priorities)[0]
    assert check.recommended_budget_us < 1000
