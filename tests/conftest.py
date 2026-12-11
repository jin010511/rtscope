"""Shared pytest fixtures: paths, task sets and compiler discovery."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

def find_cc() -> list[str] | None:
    """A working C compiler, mirroring rtscope.cli.find_compiler."""
    from rtscope.cli import find_compiler

    return find_compiler(os.environ.get("RTSCOPE_CC"))


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return ROOT


@pytest.fixture(scope="session")
def compiler() -> list[str]:
    cc = find_cc()
    if cc is None:
        pytest.skip("no C compiler available (set RTSCOPE_CC)")
    return cc


@pytest.fixture
def drone_toml(tmp_path: Path) -> Path:
    path = tmp_path / "drone.toml"
    path.write_text(
        """
[system]
name = "test-drone"
target = "qemu-aarch64le"
assignment = "auto"

[[task]]
name = "attitude"
period_ms = 2
wcet_us = 250
deadline_ms = 2

[[task]]
name = "imu"
period_ms = 2
wcet_us = 180
deadline_ms = 2

[[task]]
name = "position"
period_ms = 10
wcet_us = 620
deadline_ms = 10

[[task]]
name = "logger"
kind = "background"
repl_period_ms = 10
budget_us = 1500
""",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def csv_factory(tmp_path: Path):
    """Build a harness-style CSV with exact response times."""

    def build(rows: dict[str, list[int]], *, deadline_us: dict[str, int] | None = None,
              rt_priority: bool = True, backend: str = "posix-abs-sleep") -> Path:
        deadline_us = deadline_us or {}
        lines = [
            "# rtscope-harness test",
            "# taskset=fixture",
            f"# backend={backend}",
            "# cpu_count=4",
            f"# rt_priority={'true' if rt_priority else 'false'}",
            "task,seq,release_ns,start_ns,end_ns,response_ns,dispatch_ns,deadline_ns,miss",
        ]
        for name, responses in rows.items():
            deadline = deadline_us.get(name, 1_000_000)
            period = 2_000_000
            for index, response in enumerate(responses):
                release = 1_000_000_000 + index * period
                start = release + 40_000
                end = start + response * 1000
                miss = 1 if response * 1000 > deadline else 0
                lines.append(
                    f"{name},{index},{release},{start},{end},"
                    f"{response * 1000},{40_000},{deadline},{miss}"
                )
        path = tmp_path / "measure.csv"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    return build
