# RTScope design notes

This is the reasoning behind the numbers RTScope prints. Everything here is
implemented in `rtscope/rta.py`, `rtscope/capacity.py` and the generated
`src/rt_harness.c`; the tests in `tests/` pin the behaviour.

## 1. The system being modelled

RTScope models the way QNX applications are usually built for control work:

* **one thread per task**, `SCHED_FIFO`;
* a **fixed priority** per thread — QNX runs the highest-priority ready thread
  until it blocks or a higher one becomes ready;
* priorities **1..63** for unprivileged threads, **1..254** for root or a
  process holding `PROCMGR_AID_PRIORITY`;
* a **periodic release** per task, and a deadline relative to that release;
* **constrained deadlines**, `D ≤ T`. The loader rejects `D > T`: with one
  thread per task and one job outstanding, a deadline beyond the next release
  requires job queueing, and pretending to analyse that would be worse than
  refusing.

Out of scope, and stated as such: blocking on mutexes or synchronous IPC,
release jitter, interrupt and context-switch cost, cache and memory-bus
interference, multicore partitioning. Those are exactly the effects the
measurement half quantifies, so the report can show the gap instead of hiding
it inside an optimistic bound.

## 2. Response-time analysis

For task *i* with higher-priority set `hp(i)`, the worst-case response time is
the least fixed point of

```
R_i^(0) = C_i
R_i^(k+1) = C_i + Σ_{j∈hp(i)} ⌈R_i^(k) / T_j⌉ · C_j
```

iterated until `R_i` stops changing (schedulable, and `R_i` is the WCRT) or
exceeds `D_i` (not schedulable). All times are **integer microseconds**, and the
whole pipeline keeps them that way: utilisation is a `Fraction`, the analysis
never touches a float, and the report prints exact values. A 1 µs float error
would not change a verdict, but exactness makes the numbers reproducible and
makes the tests able to assert equals rather than approximate-equals.

If the recurrence runs past `D_i` it is abandoned — the standard early-out.
`MAX_ITERATIONS` guards against a pathological set that neither converges nor
crosses the deadline.

Utilisation is compared with the Liu–Layland bound for *n* tasks,
`U_lub(n) = n(2^(1/n) − 1)`, which is sufficient, not necessary: a set above the
bound can still be schedulable, and the exact RTA is what decides. The bound is
printed for orientation, the WCRT column is the verdict.

### Priority assignment

Three strategies, all in `rtscope/rta.py`:

| mode | rule | note |
|---|---|---|
| `rm` | shortest period first | classic; ignores deadlines |
| `dm` | shortest deadline first | better when `D < T` |
| `opa` | Audsley's optimal priority assignment | optimal for feasibility under this model |
| `declared` | as written in the task set | for reproducing an existing design |

**OPA** assigns from the lowest priority upwards. At each level every
unassigned task is tested *as if it sat at that level*, which means every other
unassigned task ends up above it:

```
candidate passes at this level  ⇔  R_candidate(hp = unassigned \ {candidate}) ≤ D_candidate
```

Because the test for independent fixed-priority preemptive tasks depends only on
the higher-priority set, the first candidate that passes can be fixed at that
level without losing feasibility; if none passes, no order exists. The test
suite checks this against exhaustive search over all permutations for 400
seeded random task sets, and asserts agreement on both feasibility and the
resulting order's feasibility.

**Why `auto` is the default.** OPA is optimal for *feasibility*, not for
response times. On the drone example it puts the 20 ms telemetry task on top,
which is feasible but leaves the 2 ms attitude loop with 170 µs of slack;
deadline monotonic leaves it with 1 750 µs. A feasibility-optimal order that is
only just feasible is a fragile order, so `auto` evaluates OPA, DM and RM and
keeps the one with the **largest minimum slack**, with OPA winning ties. On the
sensor-fusion example (`examples/deadline-pressure.toml`), RM is infeasible and
OPA/DM both achieve the only workable order — `auto` reports that order.

## 3. Idle capacity and the SCHED_SPORADIC budget

Background work (logging, uploads, model inference) must not delay control
threads. On QNX the right mechanism is the **sporadic server**: a thread that
runs at a high priority for at most `sched_ss_init_budget` out of every
`sched_ss_repl_period`, then continues at `sched_ss_low_priority` until its
budget is replenished.

Sizing that budget needs the idle time of the control schedule, not of the
average load. RTScope simulates the **critical instant**: all periodic tasks
released at `t = 0` (the worst phasing for fixed-priority preemption), executed
by priority, over one hyperperiod, with exact integer arithmetic. The simulation
runs the highest-priority ready job until it completes, the next arrival
preempts, or the horizon ends; idle gaps are accumulated with their count and
the longest one (which is also the worst-case latency a background job can
expect).

```
capacity  = idle_fraction × (1 − reserve)          reserve = 20 %
max budget = capacity × replenishment_period
```

The soundness argument is short: the sporadic thread sits at a priority below
every control thread, so it can only execute when no control job is ready —
i.e. in the idle time the simulation measured, and the budget bounds how much
CPU it can take even then. A budget at or under `capacity` therefore cannot
displace a control job *in the modelled worst case*. The 20 % reserve covers
what the model leaves out (interrupts, cache, the harness itself) and is
configurable in `capacity.DEFAULT_RESERVE`.

Two limits are worth being explicit about. The hyperperiod grows quickly with
non-harmonic periods; above 4 s of simulated horizon, or 400 000 jobs, RTScope
switches to a 50-period sample and says so in `analysis.json`
(`idle.method = "sampled"`). And on a multicore target the model is
conservative in the wrong direction: QNX will happily run background work on
another core, so the budget it suggests is a floor, not a ceiling.

## 4. Measurement methodology

The harness is generated, not generic, because the details matter:

**Release.** On QNX each thread creates its own channel and a `CLOCK_MONOTONIC`
timer whose expiry is delivered as a pulse to that channel
(`ChannelCreate` → `ConnectionId` → `SIGEV_PULSE_INIT` →
`timer_create`/`timer_settime(TIMER_ABSTIME)`), then blocks in
`MsgReceivePulse`. Three properties follow:

* the wake-up is delivered at the thread's own priority
  (`SIGEV_PULSE_PRIO_INHERIT`), so measuring does not change the scheduling
  being measured;
* an absolute first expiry plus `it_interval` means the kernel re-arms against
  the original schedule, so period error cannot accumulate over thousands of
  jobs;
* no signal handler, no lost wake-up between "check the clock" and "sleep", no
  drift from re-computing the next deadline in user space.

The host backend uses `clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME)` with the
same absolute schedule, so the same measurement code runs on a laptop or in CI.

**Timestamps.** On QNX `ClockCycles()` scaled by
`SYSPAGE_ENTRY(qtime)->cycles_per_sec`. That is a user-space read of the
free-running counter — no kernel call inside the measured interval, unlike
`clock_gettime()`. The division is split (`cycles / cps`, `cycles % cps`) so the
nanosecond conversion cannot overflow. On the host the same function is
implemented with `clock_gettime(CLOCK_MONOTONIC)`.

**What is recorded per job.** Scheduled release (from the model: `t0 + k·T`),
actual start, completion, and derived response time (`end − release`),
dispatch jitter (`start − release`) and deadline-miss flag. Response time is
deliberately measured from the *scheduled* release, not from the start, so it is
directly comparable with the WCRT bound, which also counts release-to-completion.

**No I/O in the measured path.** Samples land in a preallocated array; the CSV
and the metadata JSON are written after every thread has joined. A `printf`
inside a 2 ms loop would cost more than the WCET of the task being measured.

**Workload.** `rtscope_work()` burns the declared WCET using the same monotonic
clock (`rt_burn_us`), so the measured response of an unloaded task equals its
WCET plus dispatch, and every microsecond above that is interference. Replacing
the body with real control code is a one-file change; the harness does not
care.

**What the differences mean.**

* *response − WCET* = interference from higher-priority work plus OS overhead.
* *dispatch jitter* = how late the wake-up was; the number that collapses on
  QNX relative to a general-purpose scheduler.
* *period error* = `(start_k − start_{k−1}) − T`, which separates a
  systematically slow clock from random jitter.
* *p99 vs max* = systematic overhead vs isolated spikes: the report's verdict
  distinguishes "the bound is systematically wrong" from "the host stalled
  once", because the two call for different fixes.

## 5. Validity threats

| threat | effect | what RTScope does |
|---|---|---|
| host run without `SCHED_FIFO` | CFS lets threads be preempted for milliseconds; jitter floor is the host's | records `rt_priority=false`, refuses to call the run real-time, says so in CLI and report |
| host run on several cores | no preemption interference, so response ≈ C + dispatch | `--pin 0` reproduces single-core contention; the docs say which is which |
| container CPU throttling | occasional multi-millisecond stalls | surfaces as isolated outliers, which the p99/max verdict keeps distinct from a broken model |
| synthetic workload | cache behaviour differs from real code | stated in the README; replacing `rtscope_work()` is the documented next step |
| QNX model of interrupts | bound excludes ISR cost | measured overhead is reported as a number, not hidden |

## 6. Verification

* 94 tests, `python3 -m pytest`, ~6 s, no network and no QNX needed.
* Hand-computed WCRTs (including a three-task critical-instant case traced by
  hand) rather than values captured from the implementation.
* OPA vs exhaustive permutation search on 400 seeded random sets.
* Generated C compiled with `-Wall -Wextra -Werror` and executed; the CSV is
  parsed back and checked against the declared WCETs.
* QNX-only code compiled against signature shims that mirror the documented
  QNX 8.0 prototypes (`tests/qnx_shim/README.md` explains exactly what that
  does and does not prove).
* Report determinism: the same inputs produce byte-identical HTML.
