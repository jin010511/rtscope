# RTScope

**Predict, generate, measure — close the timing loop between your task-set analysis and QNX 8.0.**

Most robotics and aerospace teams write their control loops first and find out
on the bench, mid-flight, or in a customer's hands that a deadline is missed.
RTScope moves that discovery to your desk: describe the task set, and it tells
you whether QNX's fixed-priority scheduler can honour every deadline, generates
a buildable QNX 8.0 project for exactly that task set, and then measures what
actually happened on the target so the prediction can be checked instead of
trusted.

It is a host-side tool (Linux/macOS/Windows) that targets QNX 8.0 SDP, built for
the **QNX Global Hackathon 2026** in the *Developer Tooling & Host Tools*
category.

```
$ rtscope analyze examples/drone-flight-control.toml
┌───────────┬──────┬────────┬───────┬────────┬─────────┬──────────┬───────┬────────┐
│ task      │ prio │   T µs │  C µs │   D µs │ WCRT µs │ slack µs │  util │ verify │
├───────────┼──────┼────────┼───────┼────────┼─────────┼──────────┼───────┼────────┤
│ imu       │   61 │  2,000 │   180 │  2,000 │     430 │    1,570 │  9.0% │    MET │
│ attitude  │   62 │  2,000 │   250 │  2,000 │     250 │    1,750 │ 12.5% │    MET │
│ position  │   60 │ 10,000 │   620 │ 10,000 │   1,050 │    8,950 │  6.2% │    MET │
│ telemetry │   59 │ 20,000 │ 1,400 │ 20,000 │   2,880 │   17,120 │  7.0% │    MET │
└───────────┴──────┴────────┴───────┴────────┴─────────┴──────────┴───────┴────────┘

utilisation ████████░░░░░░░░░░░░░░░░  34.7%   RM bound 75.7%   hyperperiod 20,000 µs   headroom 65.3%
assignment deadline monotonic   ·   RM feasible  ·  DM feasible  ·  OPA feasible
background logger         prio 58  budget 1,500 µs / 10,000 µs (15.0% of CPU)   idle capacity 52.2%   FITS   max safe budget 5,224 µs
verdict    schedulable — tightest task imu keeps 1,570 µs of slack (78% of its deadline)
```

```
$ rtscope run examples/host-baseline.toml
[1/4] analyse        U = 38.5%  ·  DM  ·  schedulable
[2/4] generate       14 files in rtscope-run/project
[3/4] build          cc  ·  0 warnings
[4/4] measure        329 jobs in 2.1s  ·  backend posix-abs-sleep

│ task      │ prio │ WCRT µs │ max µs │ p99 µs │ of bound │ |jitter| µs │ miss │ verify │
│ sampler   │   61 │   4,300 │  3,159 │  2,399 │      73% │       1,358 │    0 │    MET │
│ filter    │   62 │   2,500 │  4,809 │  3,736 │     192% │       1,236 │    0 │   OVER │
│ publisher │   60 │   8,300 │  4,126 │  4,126 │      50% │         125 │    0 │    MET │
│ uplink    │   59 │  17,300 │ 12,675 │ 12,675 │      73% │         131 │    0 │    MET │

 BOUND EXCEEDED ON 1 TASK(S), NO MISSES
report     rtscope-run/report.html
```

That last line is the honest result of measuring on a general-purpose host: the
analysis bound excludes interrupt and dispatch cost, and here it shows up as
2 ms of wake-up latency on the highest-priority task. The report names it
instead of hiding it — and the same harness on QNX is where the number collapses.
`docs/example-report.html` is a report from exactly this run.

**New here?** [`docs/codelab.md`](docs/codelab.md) is a 30-minute walkthrough from
a task-set file to a measured run on a QNX 8.0 QEMU target, and
[`docs/example-report.html`](docs/example-report.html) is a report you can open
without installing anything.

## Why this exists

QNX's pitch is that your code runs *exactly when* it should. That guarantee is
only as good as the priority map and the budget map you feed it: a rate
monotonic order that is 1% off, a logging thread left at the wrong priority, a
1 kHz loop whose WCET was measured on the wrong build — each turns a hard
real-time system into a best-effort one, and none of them show up until the
system is under load.

The analysis half of the problem (response-time analysis) is textbook. The
measurement half (real jitter on the target) is where teams actually learn
something. Almost nobody closes the loop between them, because the analysis
tools speak maths and the measurement tools speak oscilloscopes.

RTScope closes it in one command, and every number it prints is something you
can re-derive or re-measure yourself.

## What it does

| step | command | what you get |
|---|---|---|
| **Analyse** | `rtscope analyze set.toml` | exact WCRT per task (integer µs), utilisation, RM bound, best priority order (RM / DM / Audsley OPA), deadline verdicts, idle capacity for background work |
| **Generate** | `rtscope gen set.toml -o out/` | a buildable QNX 8.0 project: `qcc` Makefile, boot-image buildfile fragment, one thread per task released from a **kernel timer pulse**, `SCHED_SPORADIC` background threads, CSV + metadata output |
| **Measure** | `rtscope run set.toml` | build on the host (POSIX backend) or on QNX, run every task for N seconds, record release / dispatch / completion per job |
| **Report** | `rtscope report set.toml run.csv -o report.html` | predicted vs measured per task, response-time timeline, dispatch-jitter histogram, deadline misses, verdict |

The generated code is deliberately plain C11 with no dependencies, so it builds
with `qcc` and with any host compiler — which is what lets the whole loop run
in CI without a QNX licence, and on a laptop before you touch hardware.

## Quick start (no QNX required)

```sh
git clone https://github.com/jin010511/rtscope && cd rtscope
python3 -m rtscope analyze examples/drone-flight-control.toml   # no install needed
python3 -m rtscope run examples/host-baseline.toml
open rtscope-run/report.html              # xdg-open on Linux
```

Python 3.11+ and nothing else: the tool has no runtime dependencies and runs
straight from the checkout. `python3 -m pip install -e ".[dev]"` is optional — it
installs the `rtscope` command and pytest, which `make test` uses.

`examples/host-baseline.toml` is the same shape as the drone set at ten times
the periods: a shared host can stall a thread for milliseconds, so a 2 ms
deadline set cannot be judged there. The 500 Hz drone set is what you take to
QNX; the baseline is what you can trust on a laptop and in CI.

`rtscope run` needs a C compiler (`cc`, `gcc` or `clang`; `RTSCOPE_CC` overrides).
It generates the project, builds it, runs the harness for two seconds, and
writes `report.html`, `report.md`, `measure.csv` and `measure.json` under
`rtscope-run/`.

On a general-purpose OS the harness cannot get `SCHED_FIFO` without privileges.
RTScope says so in the report instead of pretending: the numbers then show the
host's jitter floor, which is usually the reason to be on QNX in the first place.

## Quick start on QNX 8.0 (QEMU aarch64)

QNX SDP 8.0 is free for non-commercial use through
[QNX Everywhere](https://qnx.software/en/developers/get-started/qnx-everywhere).

```sh
. ~/qnx800/qnxsdp-env.sh
python3 -m rtscope gen examples/drone-flight-control.toml -o flight-ctl
cd flight-ctl
make qnx                                   # qcc -Vgcc_ntoaarch64le
sh scripts/run-on-qnx-qemu.sh              # mkqnximage -> scp -> run -> scp the CSV back
python3 -m rtscope report taskset.toml build/qnx.csv -o build/qnx-report.html
```

`docs/qnx-target.md` walks through the same steps by hand, including the
boot-image route with `mkifs` and what to check on the target
(`pidin`, `slog2info`, `/proc/boot`). The full flow takes about 45 minutes from
a clean machine.

## The QNX connection, file by file

Reviewers should not have to take "QNX" on faith. These are the places where
the project does QNX-specific work:

| where | what it does | why it is QNX, not POSIX |
|---|---|---|
| `src/rt_platform.c` → `rt_release_open()` | `ChannelCreate(0)`, `ConnectionId(0, chid, 0)`, `SIGEV_PULSE_INIT(..., SIGEV_PULSE_PRIO_INHERIT, ...)`, `timer_create(CLOCK_MONOTONIC, &event, &timer)`, `timer_settime(TIMER_ABSTIME)` | releases every job from a **kernel timer that delivers a pulse to the thread's own channel**; the pulse is received by the thread that blocked in `MsgReceivePulse()`, at its own FIFO priority |
| `rt_release_wait()` | `MsgReceivePulse(chid, &pulse, sizeof pulse, NULL)` | native message passing instead of a signal handler or a sleep loop: no lost wake-ups, no signal-mask rules, no drift |
| `rt_now_ns()` | `ClockCycles()` scaled by `SYSPAGE_ENTRY(qtime)->cycles_per_sec` | free-running counter read in user space — **no kernel call inside the measured interval**, unlike `clock_gettime()` on a context-switch-heavy system |
| `rt_set_thread_priority()` | `SchedSet(0, 0, SCHED_FIFO, &param)` | QNX kernel call (4-argument form), sets the calling thread's priority without a pthread round-trip |
| `rt_set_thread_sporadic()` | `pthread_setschedparam(..., SCHED_SPORADIC, &param)` with `sched_ss_init_budget`, `sched_ss_repl_period`, `sched_ss_max_repl` | **sporadic server**: background logging may burn at most its budget per replenishment period, then drops below every control thread |
| `src/rtscope_background.c` | starts one `SCHED_SPORADIC` thread per background task | the budget is the one RTScope computed from the idle capacity of the worst-case schedule |
| `qnx/Makefile`, `qnx/rtscope.build` | `qcc -Vgcc_ntoaarch64le` / `-Vgcc_ntox86_64`, static variant, `mkifs` file entry + `[+script]` start line | QNX toolchain, QNX image format |
| `scripts/run-on-qnx-qemu.sh` | `mkqnximage --type=qemu --arch=aarch64le`, `--ssh-ident`, `--getip` | QNX 8.0's own VM image generator and its ssh entry point |

The analysis itself is QNX-shaped too: one `SCHED_FIFO` thread per task, priority
1..63 for unprivileged threads (1..254 for root), and the generated priorities
are assigned inside that range.

## How the analysis works

For a fixed-priority preemptive set with constrained deadlines (`D ≤ T`), the
worst-case response time of task *i* is the least fixed point of

```
R_i = C_i + Σ_{j ∈ hp(i)} ⌈R_i / T_j⌉ · C_j
```

computed in integer microseconds (no floating-point drift). The tool then:

* assigns priorities three ways — rate monotonic, deadline monotonic, and
  **Audsley's OPA**, which is optimal for feasibility and is cross-checked
  against exhaustive search over every permutation in the test suite;
* with `assignment = "auto"` (default) picks the feasible order with the
  largest minimum slack, because OPA is optimal for feasibility but not for
  robustness — an order that only just meets deadlines is a bad order;
* reports utilisation against the Liu–Layland bound `n(2^(1/n) − 1)`, the
  hyperperiod, and per-task slack;
* simulates the **critical instant** over one hyperperiod to measure the idle
  time that background work may safely consume, then sizes each
  `SCHED_SPORADIC` budget from it (`docs/design.md` has the details and the
  soundness argument).

Assumptions are stated rather than hidden: independent tasks, no blocking, no
release jitter, no interrupt or context-switch cost charged to the bound. That
last one is the point of measuring: the report shows the gap between the bound
and reality as a number you can act on.

## The measurement harness

One thread per periodic task, all released against a common absolute schedule
so period error cannot accumulate. Per job it records the scheduled release,
the actual start, the completion, the response time, the dispatch jitter and a
deadline-miss flag. Samples go into a preallocated array and the CSV is written
after every thread has joined, so no allocation, I/O or `printf` happens inside
a measured interval. `SIGINT` stops the run and keeps what it has.

The job body is `rtscope_work()`, generated with a calibrated busy-wait equal to
the WCET the analysis used — that is what makes measured response times
comparable with the predicted bound. Replace each case with your real control
loop and nothing else in the harness changes.

## Testing

```sh
python3 -m pytest            # 94 tests, ~6 s, no QNX or network needed
```

The suite covers the model and its validation errors, hand-computed response
times, the OPA-versus-brute-force equivalence on 400 random task sets (with a
seeded generator), the idle simulator, the generator's build files, the report
and its escaping, the CLI's exit codes, and two compile levels of the C:

* the generated project is compiled with `-Wall -Wextra -Werror` and **run**,
  and its CSV is parsed back and checked against the WCETs;
* the same sources are compiled with `-D__QNXNTO__` against signature shims
  (`tests/qnx_shim/`) so the QNX-only path is type-checked on Linux.

The shims mirror the documented QNX 8.0 prototypes and cannot prove QNX
behaviour — only a QNX 8.0 build and run can. That is what the QEMU flow and the
demo video are for.

A GitHub Actions workflow that runs the suite on Python 3.11 and 3.12, analyses
the examples and uploads the report as an artefact is in
[`ci/github-actions-ci.yml`](ci/github-actions-ci.yml); copy it to
`.github/workflows/ci.yml` to enable it.

## Repository layout

```
rtscope/            the tool (model, rta, capacity, csrc, generate, measure, report, cli)
examples/           drone-flight-control (500 Hz), host-baseline, deadline-pressure, overload
tests/              94 tests + QNX signature shims
docs/               design notes, QNX target guide, codelab, demo script, submission text
```

Read next: [`docs/design.md`](docs/design.md) for the maths and its assumptions,
[`docs/qnx-target.md`](docs/qnx-target.md) to get it running on QNX 8.0,
[`docs/codelab.md`](docs/codelab.md) for a 30-minute hands-on walkthrough, and
[`docs/example-report.html`](docs/example-report.html) for a report you can open
right now.

## Limitations and next steps

* **Single core.** The analysis models one CPU; multicore partitioning (QNX APS)
  and SMP affinity are the natural next step.
* **No blocking.** Resource sharing (`pthread_mutex`, `MsgSend` to a server)
  needs priority-ceiling or inheritance analysis, which is not implemented;
  `docs/design.md` says what it would add.
* **Synthetic workload by default.** The harness measures the WCET you declare
  until you replace `rtscope_work()`.
* **Host dry runs are not real-time numbers.** Without `SCHED_FIFO` the report
  says so; with `--pin 0` you can at least see single-core preemption, and on
  QNX you get the real dispatcher.

## License

MIT — see `LICENSE`.
