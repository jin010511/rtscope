/* Compile-check shim for QNX 8.0 <sys/syspage.h> — signature check only.
 * See tests/qnx_shim/README.md.  Not a QNX header, not a QNX implementation. */
#ifndef RTSCOPE_SHIM_SYS_SYSPAGE_H
#define RTSCOPE_SHIM_SYS_SYSPAGE_H

#include <stdint.h>

/* QNX: SYSPAGE_ENTRY(qtime) returns a pointer to the system page's
 * qtime_entry, whose cycles_per_sec is the ClockCycles() counter rate. */
struct qtime_entry {
    uint64_t cycles_per_sec;
};

struct rt_shim_syspage {
    struct qtime_entry qtime;
};

extern struct rt_shim_syspage rt_shim_syspage_storage;

#define SYSPAGE_ENTRY(field) (&rt_shim_syspage_storage.field)

#endif /* RTSCOPE_SHIM_SYS_SYSPAGE_H */
