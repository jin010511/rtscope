"""Report rendering: HTML escaping, charts, determinism."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from rtscope.capacity import check_background, critical_instant_profile
from rtscope.measure import load_measurement, task_stats, verdict
from rtscope.model import parse_taskset
from rtscope.report import render_html, render_markdown
from rtscope.rta import analyse

FIXED = datetime(2026, 12, 16, 4, 0, tzinfo=timezone.utc)


@pytest.fixture
def scenario(csv_factory):
    taskset = parse_taskset(
        {
            "system": {"name": "unit-test-set", "assignment": "dm"},
            "task": [
                {"name": "fast", "period_ms": 2, "wcet_us": 200},
                {"name": "slow", "period_ms": 10, "wcet_us": 1200},
            ],
        }
    )
    analysis = analyse(taskset)
    measurement = load_measurement(
        csv_factory({"fast": [230, 260, 2200], "slow": [1300, 1250, 1210]})
    )
    stats = task_stats(
        measurement, taskset,
        {n: r.wcrt_us for n, r in analysis.results.items()}, analysis.priorities,
    )
    profile = critical_instant_profile(taskset.periodic, analysis.priorities)
    checks = check_background(taskset, profile, analysis.priorities)
    run_verdict = verdict(stats, measurement)
    return taskset, analysis, measurement, stats, run_verdict, profile, checks


def _html(scenario):
    taskset, analysis, measurement, stats, run_verdict, profile, checks = scenario
    return render_html(
        taskset, analysis, measurement, stats, run_verdict,
        profile=profile, background=checks, generated_at=FIXED,
    )


def test_html_contains_the_story(scenario):
    text = _html(scenario)
    assert "RTScope" in text
    taskset, analysis, measurement, stats, run_verdict, _, _ = scenario
    assert taskset.name in text
    for st in stats:
        assert st.name in text
    assert "Predicted vs measured" in text
    assert measurement.backend in text
    assert run_verdict.headline in text
    assert text.startswith("<!doctype html>")
    assert text.rstrip().endswith("</html>")


def test_html_has_charts_and_no_placeholders(scenario):
    text = _html(scenario)
    # the logo mark plus budget bars, timeline and jitter histogram
    assert text.count("<svg") == 4
    assert "@@" not in text
    for bad in ("nan", "inf", "None"):
        assert bad not in text, bad


def test_html_escapes_user_text(csv_factory):
    taskset = parse_taskset(
        {
            "system": {"name": "<script>alert(1)</script>", "assignment": "dm"},
            "task": [{"name": "fast", "period_ms": 2, "wcet_us": 200}],
        }
    )
    analysis = analyse(taskset)
    measurement = load_measurement(csv_factory({"fast": [210]}))
    stats = task_stats(measurement, taskset, {"fast": 200}, analysis.priorities)
    text = render_html(taskset, analysis, measurement, stats, verdict(stats, measurement),
                       generated_at=FIXED)
    assert "<script>alert(1)</script>" not in text
    assert "&lt;script&gt;" in text


def test_html_is_deterministic(scenario):
    assert _html(scenario) == _html(scenario)


def test_markdown_summary(scenario):
    taskset, analysis, measurement, stats, run_verdict, _, _ = scenario
    text = render_markdown(taskset, analysis, measurement, stats, run_verdict)
    assert text.startswith(f"# RTScope report — {taskset.name}")
    assert "| fast |" in text
    assert "samples" in text


def test_html_shows_the_non_real_time_warning(csv_factory):
    taskset = parse_taskset(
        {
            "system": {"name": "no-rt", "assignment": "dm"},
            "task": [{"name": "fast", "period_ms": 2, "wcet_us": 200}],
        }
    )
    analysis = analyse(taskset)
    measurement = load_measurement(csv_factory({"fast": [210]}, rt_priority=False))
    stats = task_stats(measurement, taskset, {"fast": 200}, analysis.priorities)
    text = render_html(taskset, analysis, measurement, stats, verdict(stats, measurement),
                       generated_at=FIXED)
    assert "refused SCHED_FIFO" in text
