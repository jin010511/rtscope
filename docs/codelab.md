# Codelab: a measured 500 Hz control loop on QNX 8.0 in 30 minutes

A hands-on walkthrough: take a quadcopter task set, prove it is schedulable,
generate a QNX 8.0 project for it, run it on a QEMU target, and read the report
that says whether the prediction held. Every command is copy-pasteable.

**You need:** Linux or macOS, Python 3.11+, ~10 GB free disk, a myQNX account
(free), and QEMU (`qemu-system-aarch64`).

**You will learn:** how QNX releases a periodic thread from a kernel timer
pulse, how `SchedSet` and the priority range shape a control design, what a
sporadic-server budget buys you, and how far a worst-case response-time bound is
from reality.

---

## 1. Install the QNX 8.0 SDP (10 min)

QNX SDP 8.0 is free for non-commercial use through QNX Everywhere.

1. Sign in at <https://qnx.software/en/developers/get-started/qnx-everywhere>
   and accept the non-commercial licence.
2. Install **QNX SDP 8.0** through the QNX Software Center (default location
   `~/qnx800`).
3. Load the environment and confirm the toolchain:

```sh
. ~/qnx800/qnxsdp-env.sh
qcc -V
```

You should see the available variants, including `gcc_ntoaarch64le`. That one
string is the compiler + target + ABI in one: GCC, QNX Neutrino, aarch64,
little-endian.

## 2. Describe the task set (3 min)

```sh
git clone <this repo> && cd rtscope
cat examples/drone-flight-control.toml
```

```toml
[system]
name = "drone-flight-control"
target = "qemu-aarch64le"
assignment = "auto"

[[task]]
name = "attitude"
period_ms = 2
wcet_us = 250

[[task]]
name = "imu"
period_ms = 2
wcet_us = 180

[[task]]
name = "position"
period_ms = 10
wcet_us = 620

[[task]]
name = "telemetry"
period_ms = 20
wcet_us = 1400

[[task]]
name = "logger"
kind = "background"
repl_period_ms = 10
budget_us = 1500
```

Five threads: a 500 Hz inner loop and its sensor read, a 100 Hz position loop, a
50 Hz telemetry publisher, and a logger that must never disturb any of them.
Deadlines default to the period.

## 3. Prove it (1 min)

```sh
python3 -m rtscope analyze examples/drone-flight-control.toml
```

```
┌───────────┬──────┬────────┬───────┬────────┬─────────┬──────────┬───────┬────────┐
│ task      │ prio │   T µs │  C µs │   D µs │ WCRT µs │ slack µs │  util │ verify │
├───────────┼──────┼────────┼───────┼────────┼─────────┼──────────┼───────┼────────┤
│ imu       │   61 │  2,000 │   180 │  2,000 │     430 │    1,570 │  9.0% │    MET │
│ attitude  │   62 │  2,000 │   250 │  2,000 │     250 │    1,750 │ 12.5% │    MET │
...
verdict    schedulable — tightest task imu keeps 1,570 µs of slack (78% of its deadline)
```

Read the `WCRT` column as "worst case from release to completion". `attitude` is
highest priority (62) so its WCRT is just its WCET; `imu` sits below it and
inherits one release of interference: 180 + 250 = 430 µs. The background logger
gets a sporadic budget sized from the idle capacity of the worst-case schedule —
52 % idle here, so 1 500 µs every 10 ms fits with room to spare.

Try breaking it: change `wcet_us = 250` to `1300` and re-run. The tool refuses
to bless the set and tells you which task and by how much. That refusal is the
value — you find it here, not on a drone.

## 4. Generate the QNX project (1 min)

```sh
python3 -m rtscope gen examples/drone-flight-control.toml -o flight-ctl
cd flight-ctl
ls src
```

```
rt_platform.h  rt_platform.c    QNX pulse timer + ClockCycles / POSIX fallback
rt_harness.c   rt_harness.h     one thread per task, sampling, CSV
rtscope_work.c                  the body of one job per task (replace me)
rtscope_config.h/.c             generated task table with the assigned priorities
rtscope_background.c            SCHED_SPORADIC logger
```

Open `src/rt_platform.c` and find `rt_release_open()`. On QNX it:

1. creates a channel (`ChannelCreate(0)`) — a message port owned by the thread;
2. initialises a `sigevent` that sends a pulse to that channel, at the thread's
   own priority (`SIGEV_PULSE_INIT(..., SIGEV_PULSE_PRIO_INHERIT, ...)`);
3. creates a `CLOCK_MONOTONIC` timer for it and arms it with
   `timer_settime(TIMER_ABSTIME)` and `it_interval = period`.

Then `rt_release_wait()` blocks in `MsgReceivePulse()`. When the kernel timer
fires, the thread wakes at its data priority with no signal handler and no
sleep loop — and because the interval is re-armed by the kernel against the
original schedule, period error cannot accumulate over 2 000 jobs.

`rt_now_ns()` is the other QNX detail: `ClockCycles()` scaled by
`syspage->qtime.cycles_per_sec`, a user-space counter read. No kernel call sits
inside the measured interval.

## 5. Build it (2 min)

```sh
. ~/qnx800/qnxsdp-env.sh
make qnx-static
file build/rtscope-harness.gcc_ntoaarch64le.static
```

```
... ELF 64-bit LSB executable, ARM aarch64, statically linked ...
```

That binary is what runs on the target. `make qnx` gives the dynamically linked
variant if you prefer `scp` over baking it into an image.

## 6. Boot QNX on QEMU and run it (10 min)

```sh
mkdir -p ~/qemu-img && cd ~/qemu-img
mkqnximage --type=qemu --arch=aarch64le --hostname=rtscope \
           --ssh-ident=$HOME/.ssh/id_ed25519.pub --build --run=-h
IP=$(mkqnximage --getip)
scp -i ~/.ssh/id_ed25519 \
    ~/rtscope/flight-ctl/build/rtscope-harness.gcc_ntoaarch64le.static \
    root@$IP:/data/rtscope-harness
ssh -i ~/.ssh/id_ed25519 root@$IP \
    "/data/rtscope-harness -c /data/rtscope.csv -j 2000"
scp -i ~/.ssh/id_ed25519 root@$IP:/data/rtscope.csv ~/rtscope/flight-ctl/build/qnx.csv
```

While it runs, in the VM: `pidin` shows the five threads and their priorities;
`hogs` shows the logger staying inside its budget. (If `mkqnximage` complains
about `startup-qemu-virt`, install `com.qnx.qnx800.target.qemuvirt` from the
Software Center — see `docs/qnx-target.md`.)

## 7. Read the report (2 min)

```sh
cd ~/rtscope/flight-ctl
python3 -m rtscope report taskset.toml build/qnx.csv -o build/qnx-report.html
```

Three things to look at:

* **max response vs WCRT.** `attitude` should sit at ~250 µs + a few µs; the
  difference is what QNX adds on top of the bound.
* **dispatch jitter.** The histogram should be a narrow spike. That narrowness
  is the reason to use a real-time kernel, and it is what a general-purpose OS
  cannot give you: run the same harness on your laptop (`make host`) and compare
  the two histograms side by side.
* **period error.** Near zero over thousands of jobs, because the timer is
  absolute and the kernel re-arms it.

## 8. Make it yours (5 min)

* Replace a case in `src/rtscope_work.c` with your control loop, update
  `wcet_us` to its measured worst case, re-run. Nothing else changes.
* Add a second background task and watch the capacity check divide the budget
  between them.
* Try `assignment = "rm"` on `examples/deadline-pressure.toml` and see rate
  monotonic fail where deadline monotonic succeeds at the same utilisation —
  the classic reason to question the default priority map.

## Where to go next

* `docs/design.md` — the analysis and its assumptions.
* `docs/qnx-target.md` — Raspberry Pi 5, boot-image deployment, troubleshooting.
* `rtscope analyze --json` — feed the analysis into CI and fail the build when a
  WCET change makes the set unschedulable.
