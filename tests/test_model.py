"""Task-set parsing and validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from rtscope.model import (
    BACKGROUND,
    PERIODIC,
    ModelError,
    parse_taskset,
)


def build(**overrides):
    base = {
        "system": {"name": "t", "target": "qemu-aarch64le"},
        "task": [{"name": "a", "period_ms": 10, "wcet_us": 1000}],
    }
    base.update(overrides)
    return base


def test_minimal_task_set():
    ts = parse_taskset(build())
    assert ts.name == "t"
    assert ts.target == "qemu-aarch64le"
    assert ts.assignment == "auto"
    assert len(ts.tasks) == 1
    task = ts.tasks[0]
    assert task.period_us == 10_000
    assert task.wcet_us == 1000
    assert task.deadline_us == 10_000  # defaults to the period
    assert task.kind == PERIODIC


def test_name_defaults_to_source_stem(tmp_path: Path):
    path = tmp_path / "my-set.toml"
    path.write_text(
        "[system]\ntarget = \"qemu-x86_64\"\n"
        "[[task]]\nname = \"a\"\nperiod_ms = 1\nwcet_us = 10\n",
        encoding="utf-8",
    )
    from rtscope.model import load_taskset

    ts = load_taskset(path)
    assert ts.name == "my-set"
    assert ts.target == "qemu-x86_64"


def test_fractional_milliseconds_are_exact():
    data = build(task=[{"name": "a", "period_ms": 1.5, "wcet_ms": 0.25, "deadline_ms": 1.5}])
    ts = parse_taskset(data)
    assert ts.tasks[0].period_us == 1500
    assert ts.tasks[0].wcet_us == 250
    assert ts.tasks[0].deadline_us == 1500


def test_sub_microsecond_resolution_is_rejected():
    data = build(task=[{"name": "a", "period_ms": 1.00001, "wcet_us": 100}])
    with pytest.raises(ModelError, match="whole number of microseconds"):
        parse_taskset(data)


def test_background_task_derives_demand_from_budget():
    data = build(
        task=[
            {"name": "a", "period_ms": 10, "wcet_us": 1000},
            {"name": "log", "kind": "background", "repl_period_ms": 10, "budget_us": 2000},
        ]
    )
    ts = parse_taskset(data)
    log = ts.by_name("log")
    assert log.kind == BACKGROUND
    assert log.budget_us == 2000
    assert log.repl_period_us == 10_000
    assert float(log.utilization) == pytest.approx(0.2)


def test_background_rejects_budget_beyond_period():
    # QNX: sched_ss_init_budget must be smaller than sched_ss_repl_period.
    data = build(
        task=[
            {"name": "a", "period_ms": 10, "wcet_us": 1000},
            {"name": "log", "kind": "background", "repl_period_ms": 10, "budget_us": 10_000},
        ]
    )
    with pytest.raises(ModelError, match="smaller than repl_period"):
        parse_taskset(data)


@pytest.mark.parametrize(
    "task, message",
    [
        ({"name": "a", "period_ms": 10}, "missing wcet"),
        ({"name": "a", "wcet_us": 10}, "missing period"),
        ({"name": "", "period_ms": 10, "wcet_us": 10}, "missing name"),
        ({"name": "a", "period_ms": 10, "wcet_us": 20_000}, "exceeds period"),
        ({"name": "a", "period_ms": 10, "wcet_us": 100, "deadline_ms": 20}, "exceeds period"),
        ({"name": "a", "period_ms": 10, "wcet_ms": 5, "wcet_us": 100}, "only one of"),
        ({"name": "a", "period_ms": 0, "wcet_us": 100}, "must be > 0"),
        ({"name": "a", "period_ms": 10, "wcet_us": 100, "priority": 0}, "outside 1..63"),
        ({"name": "a", "period_ms": 10, "wcet_us": 100, "priority": 99}, "outside 1..63"),
        ({"name": "a", "period_ms": 10, "wcet_us": 100, "budget_us": 500}, "background"),
    ],
)
def test_invalid_tasks(task, message):
    data = {"system": {"name": "t"}, "task": [{"name": "base", "period_ms": 20, "wcet_us": 100}, task]}
    with pytest.raises(ModelError, match=message):
        parse_taskset(data)


def test_duplicate_names():
    data = {
        "system": {"name": "t"},
        "task": [
            {"name": "a", "period_ms": 10, "wcet_us": 100},
            {"name": "a", "period_ms": 20, "wcet_us": 100},
        ],
    }
    with pytest.raises(ModelError, match="duplicate"):
        parse_taskset(data)


def test_deadline_smaller_than_wcet():
    data = build(task=[{"name": "a", "period_ms": 10, "wcet_us": 5000, "deadline_ms": 1}])
    with pytest.raises(ModelError, match="smaller than wcet"):
        parse_taskset(data)


def test_unknown_target():
    data = {"system": {"name": "t", "target": "vxworks"}, "task": [{"name": "a", "period_ms": 10, "wcet_us": 10}]}
    with pytest.raises(ModelError, match="unknown target"):
        parse_taskset(data)


def test_declared_assignment_requires_unique_priorities():
    data = {
        "system": {"name": "t", "assignment": "declared"},
        "task": [
            {"name": "a", "period_ms": 10, "wcet_us": 100},
            {"name": "b", "period_ms": 20, "wcet_us": 100, "priority": 10},
        ],
    }
    with pytest.raises(ModelError, match="needs an explicit priority"):
        parse_taskset(data)

    data["task"][0]["priority"] = 10
    with pytest.raises(ModelError, match="unique priorities"):
        parse_taskset(data)


def test_max_priority_can_be_raised_for_root():
    data = build(task=[{"name": "a", "period_ms": 10, "wcet_us": 100, "priority": 200}])
    data["system"]["max_priority"] = 254
    ts = parse_taskset(data)
    assert ts.tasks[0].priority == 200


def test_ignored_fields_produce_warnings():
    data = build(
        task=[
            {"name": "a", "period_ms": 10, "wcet_us": 1000},
            {"name": "log", "kind": "background", "repl_period_ms": 10,
             "budget_us": 1000, "period_ms": 5},
        ]
    )
    ts = parse_taskset(data)
    assert any("ignored for a background task" in w for w in ts.warnings)


def test_at_least_one_periodic_task():
    data = {
        "system": {"name": "t"},
        "task": [{"name": "log", "kind": "background", "repl_period_ms": 10, "budget_us": 1000}],
    }
    with pytest.raises(ModelError, match="at least one periodic"):
        parse_taskset(data)


def test_utilisation_is_exact():
    data = {
        "system": {"name": "t"},
        "task": [
            {"name": "a", "period_us": 3000, "wcet_us": 1000},
            {"name": "b", "period_us": 7000, "wcet_us": 1000},
        ],
    }
    ts = parse_taskset(data)
    assert str(ts.utilization) == "10/21"  # 1/3 + 1/7, no float drift
