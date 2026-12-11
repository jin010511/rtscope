"""CLI behaviour: exit codes, artefacts, and the end-to-end host run."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rtscope.cli import main


@pytest.fixture
def drone(tmp_path: Path) -> Path:
    """A small but non-trivial set: two 2 ms tasks, one background task."""
    path = tmp_path / "set.toml"
    path.write_text(
        """
[system]
name = "cli-test"
target = "qemu-aarch64le"
assignment = "auto"

[[task]]
name = "fast"
period_ms = 2
wcet_us = 200

[[task]]
name = "slower"
period_ms = 10
wcet_us = 1500

[[task]]
name = "log"
kind = "background"
repl_period_ms = 10
budget_us = 1200
""",
        encoding="utf-8",
    )
    return path


def test_analyze_success(drone, capsys):
    assert main(["analyze", str(drone), "--no-color"]) == 0
    out = capsys.readouterr().out
    assert "cli-test" in out
    assert "schedulable" in out
    assert "background log" in out


def test_analyze_writes_json(drone, tmp_path):
    target = tmp_path / "analysis.json"
    assert main(["analyze", str(drone), "--json", str(target), "--no-color"]) == 0
    payload = json.loads(target.read_text())
    assert payload["schedulable"] is True
    assert payload["taskset"]["name"] == "cli-test"


def test_analyze_reports_infeasible_example(capsys):
    path = Path(__file__).parents[1] / "examples" / "overload.toml"
    assert main(["analyze", str(path), "--no-color"]) == 1
    out = capsys.readouterr().out
    assert "infeasible" in out
    assert "fix:" in out


def test_analyze_missing_file(tmp_path, capsys):
    assert main(["analyze", str(tmp_path / "nope.toml")]) == 2
    assert "not found" in capsys.readouterr().err


def test_gen_writes_a_project(drone, tmp_path, capsys):
    out = tmp_path / "project"
    assert main(["gen", str(drone), "-o", str(out), "--no-color"]) == 0
    assert (out / "Makefile").exists()
    assert (out / "src" / "rt_harness.c").exists()
    assert "make qnx" in capsys.readouterr().out


def test_gen_refuses_to_clobber(drone, tmp_path, capsys):
    out = tmp_path / "project"
    out.mkdir()
    (out / "keep.txt").write_text("user file", encoding="utf-8")
    assert main(["gen", str(drone), "-o", str(out)]) == 2
    assert (out / "keep.txt").read_text() == "user file"
    assert main(["gen", str(drone), "-o", str(out), "--force"]) == 0
    assert (out / "keep.txt").read_text() == "user file"  # unrelated file kept
    assert (out / "Makefile").exists()


def test_report_from_a_measurement(drone, tmp_path, capsys):
    out = tmp_path / "project"
    assert main(["gen", str(drone), "-o", str(out), "--no-color"]) == 0

    csv_path = tmp_path / "m.csv"
    rows = [
        "# rtscope-harness test",
        "# backend=posix-abs-sleep",
        "# cpu_count=4",
        "# rt_priority=true",
        "task,seq,release_ns,start_ns,end_ns,response_ns,dispatch_ns,deadline_ns,miss",
    ]
    for index in range(5):
        release = 1_000_000_000 + index * 2_000_000
        rows.append(f"fast,{index},{release},{release + 30_000},{release + 260_000},260000,30000,2000000,0")
    for index in range(2):
        release = 1_000_000_000 + index * 10_000_000
        rows.append(f"slower,{index},{release},{release + 30_000},{release + 1_600_000},1600000,30000,10000000,0")
    csv_path.write_text("\n".join(rows) + "\n", encoding="utf-8")

    html = tmp_path / "report.html"
    md = tmp_path / "report.md"
    assert main(["report", str(drone), str(csv_path), "-o", str(html),
                 "--markdown", str(md), "--print-md", "--no-color"]) == 0
    html_text = html.read_text()
    assert "cli-test" in html_text
    assert "Predicted vs measured" in html_text
    assert "RTScope report — cli-test" in md.read_text()
    captured = capsys.readouterr().out
    assert "report" in captured
    assert "fast" in captured


def test_report_rejects_foreign_csv(drone, tmp_path, capsys):
    csv_path = tmp_path / "other.csv"
    csv_path.write_text(
        "task,seq,release_ns,start_ns,end_ns,response_ns,dispatch_ns,deadline_ns,miss\n"
        "unrelated,0,1,2,3,1,1,1000,0\n",
        encoding="utf-8",
    )
    assert main(["report", str(drone), str(csv_path), "-o", str(tmp_path / "r.html")]) == 2
    assert "no task from the task set" in capsys.readouterr().err


@pytest.mark.parametrize("duration", [0.8])
def test_run_end_to_end(drone, tmp_path, duration, capsys):
    from rtscope.cli import find_compiler

    if find_compiler() is None:
        pytest.skip("no host C compiler available")
    out = tmp_path / "run"
    code = main(["run", str(drone), "--out", str(out), "--duration", str(duration),
                 "--no-color", "--quiet"])
    assert code == 0
    report = out / "report.html"
    assert report.exists()
    assert "RTScope" in report.read_text()
    csv_text = (out / "measure.csv").read_text()
    assert "fast," in csv_text
    meta = json.loads((out / "measure.json").read_text())
    assert meta["backend"] == "posix-abs-sleep"
    assert meta["samples"] > 0
    assert "report" in capsys.readouterr().out


def test_run_without_compiler_explains_itself(drone, tmp_path, monkeypatch, capsys):
    import rtscope.cli as cli

    monkeypatch.setattr(cli, "find_compiler", lambda explicit=None: None)
    assert cli.main(["run", str(drone), "--out", str(tmp_path / "x")]) == 3
    assert "no C compiler found" in capsys.readouterr().err
