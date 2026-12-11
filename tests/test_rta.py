"""Response-time analysis, priority assignment and the OPA optimality check."""

from __future__ import annotations

import itertools
import random

import pytest

from rtscope.model import Task, TaskSet, parse_taskset
from rtscope.rta import (
    assign_audsley,
    assign_deadline_monotonic,
    assign_rate_monotonic,
    analyse,
    ceil_div,
    compare_assignments,
    hyperperiod,
    rate_monotonic_bound,
    response_time,
    utilization,
)


def task(name, period, wcet, deadline=None):
    return Task(name=name, period_us=period, wcet_us=wcet, deadline_us=deadline or period)


def test_ceil_div():
    assert ceil_div(1, 10) == 1
    assert ceil_div(10, 10) == 1
    assert ceil_div(11, 10) == 2
    assert ceil_div(0, 10) == 0


def test_single_task_response_time_is_its_wcet():
    t = task("a", 1000, 200)
    assert response_time(t, []) == 200


def test_response_time_hand_computed():
    # R = 300 + ceil(R/1000)*200 ; R=300 -> 500 -> 500 (fixed point)
    a = task("a", 1000, 200)
    b = task("b", 2000, 300)
    assert response_time(b, [a]) == 500


def test_response_time_critical_instant_three_tasks():
    # 1 ms task at 100 us, 2 ms at 200 us, 5 ms at 500 us, all C at the front.
    a = task("a", 1000, 100)
    b = task("b", 2000, 200)
    c = task("c", 5000, 500)
    # R_c = 500 + ceil(R/1000)*100 + ceil(R/2000)*200
    # 500 -> 800 -> 800 (fixed point: one release of each interferes)
    assert response_time(c, [a, b]) == 800  # deadline only gates the verdict, not R
    c2 = task("c", 20_000, 500)
    expected = 500
    while True:
        nxt = 500 + ceil_div(expected, 1000) * 100 + ceil_div(expected, 2000) * 200
        if nxt == expected:
            break
        expected = nxt
    assert expected == 800
    assert response_time(c2, [a, b]) == 800


def test_response_time_rejects_deadline_overflow():
    a = task("a", 1000, 600)
    b = task("b", 1000, 500, deadline=1000)
    assert response_time(b, [a]) is None


def test_rate_monotonic_bound():
    assert rate_monotonic_bound(1) == pytest.approx(1.0)
    assert rate_monotonic_bound(2) == pytest.approx(2 * (2 ** 0.5 - 1))
    assert rate_monotonic_bound(0) == 0.0


def test_hyperperiod_and_utilization():
    tasks = [task("a", 3000, 300), task("b", 5000, 500), task("c", 6000, 600)]
    assert hyperperiod(tasks) == 30_000
    assert utilization(tasks) == pytest.approx(0.1 + 0.1 + 0.1)


def test_rate_monotonic_order_is_shortest_period_first():
    tasks = [task("slow", 20_000, 100), task("fast", 1000, 100), task("mid", 5000, 100)]
    assert [t.name for t in assign_rate_monotonic(tasks)] == ["fast", "mid", "slow"]


def test_deadline_monotonic_order_uses_deadlines():
    tasks = [
        task("a", 10_000, 100, deadline=10_000),
        task("b", 20_000, 100, deadline=5_000),
    ]
    assert [t.name for t in assign_deadline_monotonic(tasks)] == ["b", "a"]


def test_audsley_finds_order_rate_monotonic_misses():
    # D != T: RM ranks the 3 ms task first and misses the 4.5 ms planner.
    tasks = [
        task("fusion", 3000, 357, deadline=1500),
        task("control", 5000, 1998, deadline=5000),
        task("planner", 6000, 2255, deadline=4500),
    ]
    order = assign_audsley(tasks)
    assert order is not None
    for index, candidate in enumerate(order):
        assert response_time(candidate, list(order[:index])) is not None

    ts = TaskSet(name="fusion", tasks=tasks)
    assert analyse(ts, assignment="rm").feasible is False
    assert analyse(ts, assignment="opa").feasible is True


def _brute_force_feasible(tasks):
    for perm in itertools.permutations(tasks):
        if all(response_time(t, list(perm[:i])) is not None for i, t in enumerate(perm)):
            return True
    return False


def test_audsley_matches_exhaustive_search():
    """OPA is optimal for this model: agree with brute force on 400 random sets."""
    rng = random.Random(20261216)
    feasible = 0
    for _ in range(400):
        n = rng.randint(2, 5)
        tasks = []
        for i in range(n):
            period = rng.choice([1000, 2000, 3000, 5000, 7000, 10_000, 20_000])
            deadline = rng.choice([period, max(1000, period // 2), max(1000, int(period * 0.75))])
            wcet = rng.randint(50, max(60, deadline // 2))
            tasks.append(Task(name=f"t{i}", period_us=period, wcet_us=wcet, deadline_us=deadline))
        opa = assign_audsley(tasks)
        expected = _brute_force_feasible(tasks)
        assert (opa is not None) is expected, tasks
        if opa is not None:
            feasible += 1
            for index, candidate in enumerate(opa):
                assert response_time(candidate, list(opa[:index])) is not None
    assert feasible > 100  # the sample is not trivially all-infeasible


def test_audsley_returns_none_for_overloaded_set():
    tasks = [task("a", 1000, 620), task("b", 1000, 520)]
    assert assign_audsley(tasks) is None


def test_analyse_assigns_descending_priorities_below_max():
    ts = parse_taskset(
        {
            "system": {"name": "t", "max_priority": 20, "assignment": "dm"},
            "task": [
                {"name": "a", "period_ms": 1, "wcet_us": 100},
                {"name": "b", "period_ms": 5, "wcet_us": 100},
                {"name": "log", "kind": "background", "repl_period_ms": 10, "budget_us": 500},
            ],
        }
    )
    result = analyse(ts)
    # One priority level is reserved underneath the periodic band for the
    # background task, so the periodic band starts at max_priority - 1.
    assert result.priorities["a"] == 19
    assert result.priorities["b"] == 18
    assert result.priorities["log"] == 17
    assert result.feasible


def test_background_always_below_periodic_tasks():
    ts = parse_taskset(
        {
            "system": {"name": "t", "assignment": "declared"},
            "task": [
                {"name": "a", "period_ms": 1, "wcet_us": 100, "priority": 40},
                {"name": "log", "kind": "background", "repl_period_ms": 10,
                 "budget_us": 500, "priority": 39},
            ],
        }
    )
    result = analyse(ts)
    assert result.priorities["log"] < result.priorities["a"]
    assert not any("not below" in w for w in result.warnings)


def test_declared_priorities_are_kept():
    ts = parse_taskset(
        {
            "system": {"name": "t", "assignment": "declared"},
            "task": [
                {"name": "a", "period_ms": 1, "wcet_us": 100, "priority": 7},
                {"name": "b", "period_ms": 2, "wcet_us": 100, "priority": 9},
            ],
        }
    )
    result = analyse(ts)
    assert result.priorities == {"a": 7, "b": 9}
    assert result.feasible


def test_auto_prefers_the_order_with_more_slack():
    ts = parse_taskset(
        {
            "system": {"name": "t", "assignment": "auto"},
            "task": [
                {"name": "attitude", "period_ms": 2, "wcet_us": 250},
                {"name": "imu", "period_ms": 2, "wcet_us": 180},
                {"name": "telemetry", "period_ms": 20, "wcet_us": 1400},
            ],
        }
    )
    result = analyse(ts)
    # OPA alone would put telemetry on top and burn the 2 ms tasks' slack.
    opa = analyse(ts, assignment="opa")
    assert result.feasible and opa.feasible
    assert result.results["attitude"].slack_us > opa.results["attitude"].slack_us
    assert result.note.startswith("auto:")


def test_auto_falls_back_to_the_order_that_fails_least():
    ts = parse_taskset(
        {
            "system": {"name": "t", "assignment": "auto"},
            "task": [
                {"name": "a", "period_ms": 1, "wcet_us": 500},
                {"name": "b", "period_ms": 2, "wcet_us": 600, "deadline_ms": 0.7},
                {"name": "c", "period_ms": 20, "wcet_us": 1000},
            ],
        }
    )
    result = analyse(ts)
    assert result.feasible is False
    assert result.results["b"].met is False  # 700 us deadline cannot hold
    assert result.results["c"].met is True  # the light task still makes it


def test_compare_assignments_reports_each_mode():
    ts = parse_taskset(
        {
            "system": {"name": "t"},
            "task": [
                {"name": "fusion", "period_ms": 3, "wcet_us": 357, "deadline_ms": 1.5},
                {"name": "control", "period_ms": 5, "wcet_us": 1998},
                {"name": "planner", "period_ms": 6, "wcet_us": 2255, "deadline_ms": 4.5},
            ],
        }
    )
    modes = compare_assignments(ts)
    assert set(modes) == {"rm", "dm", "opa"}
    assert modes["rm"] is False
    assert modes["opa"] is True
