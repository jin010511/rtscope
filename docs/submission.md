# Devpost submission — copy and paste

Category on the form: **Developer Tooling & Host Tools**

Repo: `https://github.com/jin010511/rtscope` (public, MIT)
Video: `https://youtu.be/<id>` (public, under 3:00)
Codelab (bonus prize field): `https://github.com/jin010511/rtscope/blob/main/docs/codelab.md`

---

## Project name

RTScope

## Tagline (one line)

Predict, generate and measure QNX 8.0 real-time task sets — close the loop
between response-time analysis and what the target actually does.

## Short description (about 50 words)

RTScope takes a robotics task set, proves whether QNX's fixed-priority scheduler
can meet every deadline, generates a buildable QNX 8.0 project for exactly that
task set — kernel-timer pulse releases, `SchedSet` priorities, sporadic-server
budgets — and measures the jitter on the target so the prediction can be checked
instead of trusted.

## Full description (about 250 words)

Every robotics team discovers its timing problems the same way: on the bench,
under load, after the design is frozen. RTScope moves that discovery to the
desk.

You describe the task set — period, worst-case execution time, deadline, and
which threads are best-effort. RTScope then does three things.

**It proves.** Exact fixed-priority response-time analysis in integer
microseconds: worst-case response time per task, utilisation against the
Liu–Layland bound, and a schedulable/not verdict with the tightest task's slack.
Priorities can be rate monotonic, deadline monotonic, or Audsley's optimal
priority assignment — cross-checked against exhaustive search in the test suite.
`auto` keeps the feasible order with the largest minimum slack, because an order
that only just meets deadlines is a fragile one. A background class is sized
from the idle capacity of the worst-case schedule, which becomes a
`SCHED_SPORADIC` budget.

**It generates.** A complete QNX 8.0 project: a `qcc` Makefile and `mkifs` image
fragment, one `SCHED_FIFO` thread per task, each job released by a kernel timer
delivering a pulse to the thread's own channel
(`ChannelCreate`/`SIGEV_PULSE_INIT`/`MsgReceivePulse`, `TIMER_ABSTIME`), with
timestamps from `ClockCycles()` so no kernel call sits inside the measured
interval. Background work runs as a sporadic server under the control threads.

**It measures.** The same harness runs on the host (POSIX backend, no QNX
needed, so CI can exercise the whole loop) and on QEMU aarch64 or a Raspberry
Pi 5. The report compares predicted bounds with measured response times, shows
the dispatch-jitter distribution, and separates "the model is systematically
optimistic" from "the host stalled once" — different problems, different fixes.

Everything is MIT, dependency-free C11 plus Python 3.11, with 94 tests that
compile and run the generated code.

## "Built with" tags

`python`, `c`, `qnx`, `real-time`, `scheduling`, `robotics`, `embedded`,
`response-time-analysis`, `qemu`, `static-analysis`

## Where the QNX connection is

(Devpost asks reviewers to be able to verify this; keep it in the description.)

| file | QNX API / artefact |
|---|---|
| `src/rt_platform.c` `rt_release_open()` | `ChannelCreate`, `ConnectionId`, `SIGEV_PULSE_INIT` with `SIGEV_PULSE_PRIO_INHERIT`, `timer_create`/`timer_settime(TIMER_ABSTIME)` |
| `src/rt_platform.c` `rt_release_wait()` | `MsgReceivePulse` |
| `src/rt_platform.c` `rt_now_ns()` | `ClockCycles()` scaled by `SYSPAGE_ENTRY(qtime)->cycles_per_sec` |
| `src/rt_platform.c` `rt_set_thread_priority()` | `SchedSet(0, 0, SCHED_FIFO, &param)` |
| `src/rt_platform.c` `rt_set_thread_sporadic()` | `pthread_setschedparam(SCHED_SPORADIC)` with `sched_ss_init_budget` / `sched_ss_repl_period` / `sched_ss_max_repl` |
| `src/rtscope_background.c` | one sporadic-server thread per background task |
| generated `Makefile` | `qcc -Vgcc_ntoaarch64le`, `qcc -Vgcc_ntox86_64`, static variant |
| generated `qnx/rtscope.build` | `mkifs` file entry + `[+script]` start line for a boot image |
| generated `scripts/run-on-qnx-qemu.sh` | `mkqnximage --type=qemu --arch=aarch64le`, `--ssh-ident`, `--getip` |
| demo video, 1:05–2:20 | generated code, `qcc` build, harness running in the QNX 8.0 QEMU image |

## How it was tested

* `python3 -m pytest` — 94 tests, ~6 s, no network, no QNX required.
* Generated C built with `-Wall -Wextra -Werror` by the host compiler and
  executed; the CSV parsed back and checked against declared WCETs.
* QNX-only path type-checked with `-D__QNXNTO__` against signature shims that
  mirror the documented QNX 8.0 prototypes (`tests/qnx_shim/`).
* On-target: `qcc` cross-build, `mkqnximage` QEMU aarch64 image, harness run in
  the guest (see `docs/qnx-target.md`).

## Rules checklist

- [x] Runs on QNX 8.0 or is a host tool that builds/tests/analyses software for
      QNX 8.0 — this is a host tool, and the code it generates and measures is
      QNX-targeted.
- [x] One category selected: Developer Tooling & Host Tools.
- [x] Public repository with an MIT licence visible at the top of the repo page.
- [x] Source, assets, build and run instructions in the repository.
- [x] Instructions name the QNX version (8.0), target (QEMU aarch64le /
      Raspberry Pi 5) and toolchain (`qcc`, `gcc_ntoaarch64le`).
- [x] Description tells reviewers where the QNX connection is (table above).
- [x] Demo video under 3 minutes, public on YouTube, no third-party marks or music.
- [x] Bonus codelab entered: `docs/codelab.md`.
- [x] Project created during the submission period (Nov 2 – Dec 15, 2026), new repo.
- [x] Entrant: JIN GYU KIM, individual, 18+.

## Suggested "try it" block for the description (optional)

```
git clone https://github.com/jin010511/rtscope
cd rtscope && python3 -m pip install -e ".[dev]"
python3 -m rtscope analyze examples/drone-flight-control.toml
python3 -m rtscope run examples/host-baseline.toml   # host dry run, no QNX needed
```

No QNX licence is needed to reproduce the analysis and the host measurement; the
QNX build needs QNX SDP 8.0, which is free for non-commercial use through QNX
Everywhere.
