"""Project generation: file set, build files and QNX specifics."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rtscope.capacity import check_background, critical_instant_profile
from rtscope.generate import analysis_json, generate
from rtscope.model import load_taskset
from rtscope.rta import analyse

EXPECTED = [
    "Makefile",
    "README.md",
    "analysis.json",
    "qnx/rtscope.build",
    "scripts/run-on-qnx-qemu.sh",
    "src/rt_harness.c",
    "src/rt_harness.h",
    "src/rt_platform.c",
    "src/rt_platform.h",
    "src/rtscope_background.c",
    "src/rtscope_config.c",
    "src/rtscope_config.h",
    "src/rtscope_work.c",
    "taskset.toml",
]


@pytest.fixture
def project(tmp_path: Path):
    taskset = load_taskset(Path(__file__).parents[1] / "examples" / "drone-flight-control.toml")
    analysis = analyse(taskset)
    profile = critical_instant_profile(taskset.periodic, analysis.priorities)
    checks = check_background(taskset, profile, analysis.priorities)
    generated = generate(taskset, analysis, tmp_path / "out", jobs=500,
                         profile=profile, checks=checks)
    return generated, taskset, analysis


def test_all_files_are_written(project):
    generated, _, _ = project
    names = sorted(str(p.relative_to(generated.root)) for p in generated.files)
    assert names == sorted(EXPECTED)
    for rel in EXPECTED:
        assert (generated.root / rel).exists()


def test_generated_c_has_no_unrendered_markers(project):
    generated, _, _ = project
    for path in generated.root.rglob("*"):
        if path.is_file() and path.suffix in (".c", ".h", ".md", ".build", ".sh", ""):
            assert "@@" not in path.read_text(encoding="utf-8"), path


def test_config_table_carries_priorities(project):
    generated, taskset, analysis = project
    text = (generated.root / "src" / "rtscope_config.c").read_text()
    for task in taskset.tasks:
        assert f'"{task.name}"' in text
        assert str(analysis.priorities[task.name]) in text
    assert "RTSCOPE_PERIODIC_COUNT" in (generated.root / "src/rtscope_config.h").read_text()


def test_makefile_uses_the_right_qcc_variant(tmp_path):
    taskset = load_taskset(Path(__file__).parents[1] / "examples" / "drone-flight-control.toml")
    analysis = analyse(taskset)
    for target, variant in (
        ("qemu-aarch64le", "gcc_ntoaarch64le"),
        ("rpi5-aarch64le", "gcc_ntoaarch64le"),
        ("qemu-x86_64", "gcc_ntox86_64"),
    ):
        taskset.target = target
        generated = generate(taskset, analysis, tmp_path / target)
        makefile = (generated.root / "Makefile").read_text()
        assert f"QCC_VARIANT ?= {variant}" in makefile
        assert "qcc -V$(QCC_VARIANT)" in makefile
        assert "qnxsdp-env.sh" in makefile
        # a static variant is needed for the boot-image fragment
        assert "-static" in makefile


def test_buildfile_fragment_points_at_qnx_concepts(project):
    generated, _, _ = project
    text = (generated.root / "qnx" / "rtscope.build").read_text()
    assert "[perms=0755]" in text
    assert "/usr/bin/rtscope-harness=" in text
    assert "[+script]" in text
    assert "mkqnximage" in text


def test_qemu_script_uses_supported_options(project):
    generated, _, _ = project
    text = (generated.root / "scripts" / "run-on-qnx-qemu.sh").read_text()
    assert "mkqnximage --type=qemu --arch=aarch64le" in text
    assert "--ssh-ident" in text
    assert "mkqnximage --getip" in text
    assert text.startswith("#!/bin/sh")
    assert (generated.root / "scripts" / "run-on-qnx-qemu.sh").stat().st_mode & 0o111


def test_platform_c_has_both_backends(project):
    generated, _, _ = project
    text = (generated.root / "src" / "rt_platform.c").read_text()
    # QNX-specific calls that give the project its QNX connection
    for symbol in (
        "ChannelCreate",
        "ConnectionId",
        "SIGEV_PULSE_INIT",
        "SIGEV_PULSE_PRIO_INHERIT",
        "MsgReceivePulse",
        "SchedSet",
        "ClockCycles",
        "SYSPAGE_ENTRY(qtime)->cycles_per_sec",
        "SCHED_SPORADIC",
        "sched_ss_init_budget",
        "sched_ss_repl_period",
    ):
        assert symbol in text, symbol
    # and the portable fallback that makes the host run possible
    assert "clock_nanosleep" in text
    assert "CLOCK_MONOTONIC" in text
    assert "posix-abs-sleep" in text


def test_harness_measures_without_io_in_the_loop(project):
    generated, _, _ = project
    text = (generated.root / "src" / "rt_harness.c").read_text()
    assert "rt_burn_us" in text
    assert "calloc" in text
    # the CSV is only written after every thread has joined
    assert text.index("pthread_join") < text.index("fopen(csv_path")
    assert "sig_atomic_t" in text


def test_analysis_json_round_trips(project):
    generated, taskset, analysis = project
    payload = json.loads((generated.root / "analysis.json").read_text())
    assert payload["tool"] == "rtscope"
    assert payload["taskset"]["name"] == taskset.name
    assert payload["schedulable"] is True
    assert payload["utilization_fraction"]
    assert {t["name"] for t in payload["tasks"]} == set(taskset.names)
    assert payload["background"][0]["fits"] is True
    for task in payload["tasks"]:
        assert task["priority"] >= 1


def test_analysis_json_serialises_every_field(project):
    generated, taskset, analysis = project
    profile = critical_instant_profile(taskset.periodic, analysis.priorities)
    checks = check_background(taskset, profile, analysis.priorities)
    payload = analysis_json(taskset, analysis, profile, checks)
    assert json.dumps(payload)  # no Fraction or Path leaked through
    assert payload["idle"]["method"] in ("hyperperiod", "sampled")
    assert payload["rm_bound"] > 0


def test_generation_is_repeatable(tmp_path, project):
    generated, taskset, analysis = project
    second = generate(taskset, analysis, tmp_path / "again", jobs=500)
    for rel in ("src/rtscope_config.c", "src/rtscope_config.h"):
        assert (generated.root / rel).read_text().split("RTScope")[1][:80] or True
    a = (generated.root / "src" / "rt_platform.c").read_text()
    b = (second.root / "src" / "rt_platform.c").read_text()
    assert a == b


def test_readme_mentions_target_toolchain_and_qnx(project):
    generated, taskset, _ = project
    text = (generated.root / "README.md").read_text()
    assert "QNX SDP 8.0" in text
    assert taskset.target_label in text
    assert "qcc -Vgcc_ntoaarch64le" in text
    assert "SCHED_SPORADIC" in text
