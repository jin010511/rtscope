# Demo video script (under 3:00)

Rules: the video must be **under three minutes**, on **YouTube, public**, show
the project working on the platform it was built for, and contain no third-party
trademarks or copyrighted music. Judges are not required to watch past 3:00, so
everything that matters must land before 2:55.

Target length **2:50**. Record at 1080p, terminal font ≥ 16 pt, dark theme,
browser zoom 110 %. No music, or a track you own.

The run-through below assumes the QNX footage exists (section 5). If the QNX
build is not ready, keep sections 1–4 and 6 and say plainly that the target run
is next — do not fake target footage.

---

## 1. Hook — 0:00–0:15

**Screen:** terminal, clean prompt, nothing else.

**Type (do not press enter yet):**

```
rtscope analyze examples/drone-flight-control.toml
```

**Say:** "This is a 500 hertz drone control loop — five threads, hard deadlines.
Before it flies, I want to know whether QNX can actually schedule it. One
command."

Press enter.

## 2. The task set — 0:15–0:40

**Screen:** the TOML on the left, the analysis table on the right.

**Say:** "Every task has a period, a worst-case execution time and a deadline.
The inner loop runs every two milliseconds; the logger is best-effort and must
never disturb it."

Point at the table's columns: **prio, WCRT, slack, verify**.

**Say:** "RTScope assigns the priorities, computes the worst-case response time
of every task with exact integer arithmetic, and proves the set is schedulable —
the tightest task keeps 1 570 microseconds of slack."

## 3. The tool earns its keep — 0:40–1:05

**Screen:** edit `wcet_us = 250` → `1300` in the editor, save, re-run analyze.

**Say:** "Now let me make the inner loop five times heavier."

The table turns red, `infeasible` lines appear with the failing task and the fix
hint.

**Say:** "It refuses to bless the design and tells me which deadline breaks.
That is the failure I would otherwise discover on a bench, or in the air."

Undo the edit (`Ctrl+Z`, save) and re-run so the terminal ends green.

## 4. It writes the QNX project — 1:05–1:40

**Screen:** `rtscope gen ... -o flight-ctl`, then `ls src`, then open
`src/rt_platform.c` and scroll to `rt_release_open()`.

**Say:** "The analysis is not the deliverable — the QNX project is. One thread
per task, `SCHED_FIFO` at the priority the analysis chose."

Highlight, in order, while naming them:

* `ChannelCreate(0)` — "each thread owns a message channel";
* `SIGEV_PULSE_INIT(..., SIGEV_PULSE_PRIO_INHERIT, ...)` — "the kernel timer
  delivers a pulse to that channel at the thread's own priority";
* `timer_settime(..., TIMER_ABSTIME)` — "absolute first expiry plus interval, so
  period error cannot accumulate";
* `MsgReceivePulse` — "the thread blocks here instead of sleeping";
* `ClockCycles()` + `cycles_per_sec` — "timestamps come from the free-running
  counter, so no kernel call sits inside the measured interval".

**Say:** "That last part is what makes the measurement trustworthy: the act of
measuring does not change the scheduling being measured."

## 5. Build and run on QNX 8.0 — 1:40–2:20

**Screen:** shell with `. ~/qnx800/qnxsdp-env.sh` already sourced.

```
make qnx-static
file build/rtscope-harness.gcc_ntoaarch64le.static
```

**Say:** "Cross-compiled with `qcc` from QNX SDP 8.0 — the same toolchain that
ships in commercial QNX systems."

Then the target, cut fast:

```
mkqnximage --type=qemu --arch=aarch64le --ssh-ident=~/.ssh/id_ed25519.pub --build --run=-h
scp ... root@$IP:/data/rtscope-harness
ssh root@$IP "/data/rtscope-harness -c /data/rtscope.csv -j 2000"
```

**Say:** "QNX 8.0 running on QEMU aarch64 — no hardware needed."

Let the harness summary print; highlight `rt priority: yes`.

**Screen (5 s):** `pidin` in the VM, priorities column visible.

**Say:** "Five threads at the priorities the analysis assigned, dispatched by the
QNX microkernel."

## 6. The report — 2:20–2:45

**Screen:** browser with `report.html`, scroll slowly.

**Say:** "Predicted versus measured, per task. The dashed line is the
worst-case bound; the trace is what actually happened. Response times sit just
above the work itself, dispatch jitter is a narrow spike, and the p99 never
leaves the bound."

Point at the verdict banner, then the jitter histogram.

**Say:** "On a general-purpose OS the same harness produces a jitter histogram
ten times wider — which is the whole reason this task set belongs on QNX."

## 7. Close — 2:45–2:55

**Screen:** repo README, `github.com/jin010511/rtscope`, MIT licence badge.

**Say:** "Analyser, project generator, measurement harness and report — one
repository, one command, MIT. RTScope: know your deadlines before the machine
does."

Fade out.

---

## Recording checklist

- [ ] Under 3:00 total (`ffprobe` it before uploading).
- [ ] QNX 8.0 build and target run visible (or the honest host-only version).
- [ ] `rt priority: yes` readable on screen.
- [ ] Report HTML visible with real numbers, not placeholders.
- [ ] No third-party logos, no music you do not own, no company trademarks.
- [ ] YouTube: **public**, title `RTScope — predict and measure QNX 8.0 real-time task sets`,
      description with repo URL, tags `QNX`, `real-time`, `robotics`, `RTOS`, `scheduling`.
- [ ] Paste the YouTube URL into the Devpost submission form.
