"""The generated C really compiles and really measures.

Two levels:

* host build + run — the whole loop with the POSIX backend, which is also what
  CI on a machine without QNX exercises;
* QNX build — the same sources with ``-D__QNXNTO__`` against the signature
  shims in ``tests/qnx_shim``, so the QNX-only code path is at least
  type-checked.  It does not prove QNX behaviour; running the project on a QNX
  8.0 image does that.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from rtscope.capacity import check_background, critical_instant_profile
from rtscope.generate import generate
from rtscope.measure import load_measurement
from rtscope.model import load_taskset
from rtscope.rta import analyse

ROOT = Path(__file__).resolve().parents[1]
SHIM = ROOT / "tests" / "qnx_shim"
SOURCES = [
    "src/rt_platform.c",
    "src/rt_harness.c",
    "src/rtscope_work.c",
    "src/rtscope_config.c",
    "src/rtscope_background.c",
]


@pytest.fixture
def project(tmp_path):
    taskset = load_taskset(ROOT / "examples" / "drone-flight-control.toml")
    analysis = analyse(taskset)
    profile = critical_instant_profile(taskset.periodic, analysis.priorities)
    checks = check_background(taskset, profile, analysis.priorities)
    return generate(taskset, analysis, tmp_path / "p", jobs=400, profile=profile, checks=checks), taskset


def _compile(compiler, root, out, extra=()):
    cmd = compiler + [
        "-O2",
        "-std=gnu11",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-pthread",
        "-D_GNU_SOURCE",
        *extra,
        "-o",
        str(out),
        *[str(root / src) for src in SOURCES],
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stderr.strip() == ""  # -Werror already, but insist on silence
    return out


def test_host_build_is_warning_free(project, compiler):
    generated, _ = project
    _compile(compiler, generated.root, generated.root / "build" / "harness")


def test_host_run_produces_parseable_samples(project, compiler):
    generated, taskset = project
    binary = _compile(compiler, generated.root, generated.root / "build" / "harness")
    csv = generated.root / "build" / "run.csv"
    meta = generated.root / "build" / "run.json"
    result = subprocess.run(
        [str(binary), "-c", str(csv), "-m", str(meta), "-j", "3000", "-d", "0.7", "-q"],
        capture_output=True,
        text=True,
    )
    # 5 means "SCHED_FIFO refused", which is expected for an unprivileged run
    assert result.returncode in (0, 5), result.stdout + result.stderr
    measurement = load_measurement(csv)
    assert measurement.backend == "posix-abs-sleep"
    assert set(measurement.tasks) == {t.name for t in taskset.periodic}
    for name, samples in measurement.tasks.items():
        assert len(samples) > 5, name
        assert all(s.response_ns > 0 for s in samples)
        # the synthetic job burns its WCET, so the response can never be shorter
        task = taskset.by_name(name)
        assert min(s.response_ns for s in samples) >= task.wcet_us * 1000 * 0.9
    payload = json.loads(meta.read_text())
    assert payload["backend"] == "posix-abs-sleep"
    assert payload["cpu_count"] >= 1
    assert payload["jobs_per_task"] == 3000


def test_qnx_code_path_type_checks_against_shim(project, compiler):
    generated, _ = project
    for src in SOURCES:
        out = generated.root / "build" / (Path(src).stem + ".o")
        cmd = compiler + [
            "-c",
            "-std=gnu11",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-D__QNXNTO__",
            "-DRTSCOPE_SHIM=1",
            "-DRTSCOPE_WITH_BACKGROUND=1",
            "-I",
            str(SHIM),
            "-o",
            str(out),
            str(generated.root / src),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        assert result.returncode == 0, f"{src}:\n{result.stderr}"


def test_qnx_platform_uses_the_channel_pulse_pattern(project):
    generated, _ = project
    text = (generated.root / "src" / "rt_platform.c").read_text()
    qnx = text.split("#else /* !__QNXNTO__ */")[0]
    # one channel per thread, pulse delivered with inherited priority
    assert "ChannelCreate(0)" in qnx
    assert "ConnectionId(0, release->chid, 0)" in qnx
    assert "SIGEV_PULSE_PRIO_INHERIT" in qnx
    assert "MsgReceivePulse" in qnx
    # drift-free periodic release: absolute first expiry + interval
    assert "TIMER_ABSTIME" in qnx
    assert "it_interval" in qnx
    # no syscall in the measured interval
    assert "ClockCycles" in qnx
    assert "SYSPAGE_ENTRY(qtime)->cycles_per_sec" in qnx
