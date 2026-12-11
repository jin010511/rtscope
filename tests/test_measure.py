"""Measurement parsing, statistics and the verdict tiers."""

from __future__ import annotations

from pathlib import Path

import pytest

from rtscope.measure import (
    MeasurementError,
    load_measurement,
    percentile,
    task_stats,
    verdict,
)
from rtscope.model import parse_taskset


@pytest.fixture
def taskset():
    return parse_taskset(
        {
            "system": {"name": "t", "assignment": "dm"},
            "task": [
                {"name": "fast", "period_ms": 2, "wcet_us": 200},
                {"name": "slow", "period_ms": 10, "wcet_us": 1000},
            ],
        }
    )


def test_load_reads_metadata(csv_factory):
    path = csv_factory({"fast": [250, 260], "slow": [1200]}, backend="qnx-pulse")
    measurement = load_measurement(path)
    assert measurement.backend == "qnx-pulse"
    assert measurement.cpu_count == 4
    assert measurement.jobs_per_task == 0
    assert measurement.total_samples == 3
    assert set(measurement.tasks) == {"fast", "slow"}


def test_percentile_is_nearest_rank():
    values = list(range(1, 101))
    assert percentile(values, 50) == 50
    assert percentile(values, 99) == 99
    assert percentile(values, 100) == 100
    assert percentile([], 99) == 0
    assert percentile([7], 99) == 7


def test_task_stats_fields(csv_factory, taskset):
    path = csv_factory({"fast": [200, 300, 400], "slow": [1100]})
    measurement = load_measurement(path)
    stats = task_stats(measurement, taskset, {"fast": 350, "slow": 1000},
                       {"fast": 63, "slow": 62})
    by_name = {s.name: s for s in stats}
    fast = by_name["fast"]
    assert fast.priority == 63
    assert fast.count == 3
    assert fast.max_response_us == 400
    assert fast.p99_response_us == 400
    assert fast.mean_response_us == 300
    assert fast.overhead_us == 50
    assert fast.bound_ratio == pytest.approx(400 / 350)
    assert fast.verdict == "over"
    slow = by_name["slow"]
    assert slow.verdict == "miss"  # 1100 > 1000 predicted, and no deadline given?


def test_missing_column_is_an_error(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("task,seq\nfast,0\n", encoding="utf-8")
    with pytest.raises(MeasurementError, match="missing column"):
        load_measurement(path)


def test_empty_measurement_is_an_error(tmp_path):
    path = tmp_path / "empty.csv"
    path.write_text("# only metadata\n", encoding="utf-8")
    with pytest.raises(MeasurementError, match="no CSV header"):
        load_measurement(path)


def test_missing_file(tmp_path):
    with pytest.raises(MeasurementError, match="not found"):
        load_measurement(tmp_path / "nope.csv")


def _stats_with(csv_factory, taskset, responses, predicted):
    measurement = load_measurement(csv_factory({"fast": responses, "slow": [1000]}))
    stats = task_stats(measurement, taskset, {"fast": predicted, "slow": 1000},
                       {"fast": 63, "slow": 62})
    return stats, measurement


def test_verdict_held(csv_factory, taskset):
    stats, measurement = _stats_with(csv_factory, taskset, [150, 160, 170], 400)
    result = verdict(stats, measurement)
    assert result.level == "held"


def test_verdict_isolated_outlier(csv_factory, taskset):
    responses = [150] * 99 + [900]
    stats, measurement = _stats_with(csv_factory, taskset, responses, 400)
    # p99 stays inside the bound, one job went over it, nothing missed.
    assert stats[0].p99_response_us <= 400
    result = verdict(stats, measurement)
    assert result.level == "outlier"
    assert "outlier" in result.headline


def test_verdict_over_bound(csv_factory, taskset):
    responses = [800] * 200
    stats, measurement = _stats_with(csv_factory, taskset, responses, 400)
    result = verdict(stats, measurement)
    assert result.level == "over"
    assert "no misses" in result.headline


def test_verdict_miss(csv_factory, taskset):
    responses = [2500] * 5
    stats, measurement = _stats_with(csv_factory, taskset, responses, 400)
    assert stats[0].misses == 5
    result = verdict(stats, measurement)
    assert result.level == "miss"


def test_dispatch_jitter_and_period_error(csv_factory, taskset):
    # the fixture uses 40 us dispatch delay and a 2 ms period
    path = csv_factory({"fast": [200, 200, 200], "slow": [1000]})
    measurement = load_measurement(path)
    stats = task_stats(measurement, taskset, {"fast": 400, "slow": 1000},
                       {"fast": 63, "slow": 62})
    fast = stats[0]
    assert fast.max_abs_dispatch_us == 40
    assert fast.max_period_error_us == 0
