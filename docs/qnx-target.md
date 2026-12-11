# Running an RTScope project on QNX 8.0

Targets covered: **QEMU aarch64le** (no hardware needed) and **Raspberry Pi 5**
(aarch64le). Toolchain: `qcc` from **QNX SDP 8.0**, free for non-commercial use
through [QNX Everywhere](https://qnx.software/en/developers/get-started/qnx-everywhere).

Everything below is the flow the generated `scripts/run-on-qnx-qemu.sh`
automates; running it by hand once is the best way to see where the QNX pieces
are.

## 1. Get and install the SDP

1. Create a myQNX account at <https://qnx.software/en/developers/get-started/qnx-everywhere>
   and accept the non-commercial licence.
2. Download **QNX SDP 8.0** through the QNX Software Center (the SDP is not a
   plain public download; it needs the account and licence acceptance).
3. Install to the default location, `~/qnx800`.
4. Load the environment in every shell that builds:

```sh
. ~/qnx800/qnxsdp-env.sh
qcc -V              # lists the compiler variants, e.g. gcc_ntoaarch64le
```

`qcc -Vgcc_ntoaarch64le` is the aarch64 little-endian variant used by both QEMU
`virt` and the Raspberry Pi 5. `qcc -Vgcc_ntox86_64` builds for x86_64 QEMU.

## 2. Build the harness

```sh
rtscope gen examples/drone-flight-control.toml -o flight-ctl
cd flight-ctl
. ~/qnx800/qnxsdp-env.sh
make qnx                 # dynamic, for scp
make qnx-static          # static, for the boot image
```

The build produces `build/rtscope-harness.gcc_ntoaarch64le[.static]`. Both are
plain C11 against libc; the only QNX-specific code is in `src/rt_platform.c`.

Sanity check the ELF on the host:

```sh
file build/rtscope-harness.gcc_ntoaarch64le.static      # ELF 64-bit, ARM aarch64
```

## 3. Boot a QNX 8.0 QEMU target

`mkqnximage` is the QNX utility that builds and runs VM images:

```sh
mkdir -p ~/qnx-qemu-aarch64le && cd ~/qnx-qemu-aarch64le
mkqnximage --type=qemu --arch=aarch64le --hostname=rtscope \
           --ssh-ident=$HOME/.ssh/id_ed25519.pub \
           --build --run=-h          # build and run headless
IP=$(mkqnximage --getip)             # waits for the image to come up
ssh -i ~/.ssh/id_ed25519 root@$IP
```

Notes from the field:

* QEMU on an Ubuntu host supports x86_64 and aarch64 guests; VMware and
  VirtualBox images are x86_64 only.
* The aarch64 QEMU target needs the `startup-qemu-virt` startup binary and the
  virtio drivers. The QEMU quickstart package
  (`com.qnx.qnx800.quickstart.qemu`) brings them; if `mkifs` reports
  `Host file 'startup-qemu-virt' not available`, install
  `com.qnx.qnx800.target.qemuvirt` (and optionally
  `com.qnx.qnx800.target.driver.virtio.devb`) from the QNX Software Center and
  rebuild with `--clean --build`.
* If the guest boot logs mention `slogger2` / SLM races on aarch64, set
  `OPT_SLM='no'` in the image's `local/options` and rebuild — that is the same
  setting the Momentics aarch64 QEMU target uses.
* `mkqnximage --getip` needs the host and guest on the same network. If it
  returns nothing, read the address from `ifconfig` on the QEMU console and pass
  it explicitly.

## 4. Deploy and run

### Route A — copy into the running image (recommended)

```sh
scp -i ~/.ssh/id_ed25519 build/rtscope-harness.gcc_ntoaarch64le.static \
    root@$IP:/data/rtscope-harness
ssh -i ~/.ssh/id_ed25519 root@$IP \
    "/data/rtscope-harness -c /data/rtscope.csv -m /data/rtscope.json -j 2000"
scp -i ~/.ssh/id_ed25519 root@$IP:/data/rtscope.csv build/qnx.csv
```

`/data` is the read-write partition of a `mkqnximage` image. The console output
has this shape — the numbers below come from a host run and are here only to
show the format; the target's numbers are the point of running it:

```
RTScope harness 0.1.0 | backend=qnx-pulse | cpus=<n> | rt priority: yes
task              prio    jobs   max_resp_us     mean_us   miss
imu                 61    2000              -           -      -
attitude            62    2000              -           -      -
...
```

`rt priority: yes` is the line that proves `SchedSet` succeeded — an
unprivileged POSIX host prints `NO` there instead.

### Route B — bake it into the boot image

Use `build/qnx/rtscope.build` as the template:

1. build with `make qnx-static` (no shared-library bookkeeping in the image);
2. add the file entry to the BSP/`mkqnximage` buildfile
   (`output/build/ifs.build`):

   ```
   [perms=0755] /usr/bin/rtscope-harness=build/rtscope-harness.gcc_ntoaarch64le.static
   ```

   and make sure `--repos` (or `mkifs -r`) can find that path;
3. add the start line inside the existing `[+script] .script = { ... }` block:

   ```
   rtscope-harness -c /data/rtscope.csv -j 2000 &
   ```

4. `mkqnximage --build --run` (or `mkifs -v board.build ifs.bin`).

## 5. Verify the QNX behaviour, not just the output

```sh
pidin arg                       # threads and their priorities
pidin -p rtscope-harness info   # priorities, policy, CPU
hogs -s 2                       # where the CPU time went
slog2info | tail -20            # anything the OS logged
```

With `-DRTSCOPE_WITH_BACKGROUND=1` (the generated background threads), `pidin`
shows the logger's priority dropping from its high priority to the low one when
its budget is exhausted, and recovering on replenishment — the sporadic server
doing exactly what the analysis predicted.

A single-core comparison is worth doing too: on a multi-core image the tasks run
in parallel, so response times show dispatch but not preemption. Run the same
task set on an image built with one CPU (or with all harness threads pinned via
QNX runmasks) to see the interference the WCRT bound describes.

## 6. Interpret

```sh
rtscope report taskset.toml build/qnx.csv -o build/qnx-report.html
```

Things to look at, in order:

1. `rt priority: yes` in the metadata and the badge line.
2. **max response vs WCRT** — how much overhead QNX adds on top of the bound.
   A few percent is normal (interrupts, cache); a factor of two means the WCETs
   are optimistic.
3. **dispatch jitter** — the histogram should be a narrow spike at a few
   microseconds. If it is wide, something else is running at the same or higher
   priority.
4. **period error** — should be near zero over thousands of jobs; the absolute
   timer plus `it_interval` is what delivers that.
5. deadline misses — should be zero if the analysis said schedulable and the
   WCETs are real.

## Troubleshooting

| symptom | likely cause |
|---|---|
| `qcc: command not found` | `qnxsdp-env.sh` not sourced, or SDP installed elsewhere (`QNX_ENV=...`) |
| `Host file 'startup-qemu-virt' not available` | missing `com.qnx.qnx800.target.qemuvirt` package (aarch64 images) |
| `SCHED_FIFO was refused` on the target | running as a non-root user without `PROCMGR_AID_PRIORITY` |
| `timer_create: Invalid argument` | the sigevent was not initialised with `SIGEV_PULSE_INIT` (a plain `SIGEV_SIGNAL` timer works but wakes the process, not the thread) |
| jitter of hundreds of µs on the target | another thread at the same priority, or the timer pulse is being delivered at a promoted priority because `SIGEV_PULSE_PRIO_INHERIT` was dropped |
| `mkqnximage --getip` empty | host and guest not on the same subnet; use the address printed by `ifconfig` in the guest |
