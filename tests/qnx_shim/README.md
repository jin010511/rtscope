# QNX API signature shim (compile check only)

These headers are **not** QNX headers and do not implement QNX behaviour.

RTScope's generated harness has two backends in one file, selected by
`__QNXNTO__`. CI runs on Linux, so without QNX SDP 8.0 the QNX branch would
never be compiled and a typo there would only surface on the target. This shim
declares the QNX 8.0 functions, types and macros that the generated code uses,
with the prototypes copied from the QNX SDP 8.0 C Library Reference, so
`zig cc -D__QNXNTO__ -I tests/qnx_shim -c src/rt_platform.c` type-checks the
real code path:

| symbol | QNX 8.0 documentation |
|---|---|
| `ChannelCreate`, `ChannelDestroy`, `ConnectionId`, `MsgReceivePulse` | `sys/neutrino.h`, C Library Reference |
| `SchedSet(pid, tid, policy, param)` | C Library Reference, `SchedSet()` |
| `ClockCycles()` | C Library Reference; rate from `SYSPAGE_ENTRY(qtime)->cycles_per_sec` |
| `SIGEV_PULSE_INIT(event, coid, prio, code, value)`, `SIGEV_PULSE_PRIO_INHERIT` | `sigevent` in `sys/siginfo.h` |
| `struct _pulse` | `_pulse` in `sys/neutrino.h` |
| `SCHED_SPORADIC` and `sched_ss_*` fields | `sched_param` in `<sched.h>` (POSIX) |

What this catches: wrong argument counts, wrong types, misspelled members,
missing includes. What it cannot catch: anything that depends on QNX actually
running (priority enforcement, pulse delivery, budget accounting). Those are
what the QNX image run is for.

The shim is deliberately inert: `SIGEV_PULSE_INIT` discards its arguments, and
`SYSPAGE_ENTRY` points at a zeroed struct, because the only goal is to make the
QNX code path *compile*.
