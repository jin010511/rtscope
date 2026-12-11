/* Compile-check shim for QNX 8.0 <sys/neutrino.h> — signature check only.
 * See tests/qnx_shim/README.md.  Not a QNX header, not a QNX implementation. */
#ifndef RTSCOPE_SHIM_SYS_NEUTRINO_H
#define RTSCOPE_SHIM_SYS_NEUTRINO_H

#include <stddef.h>
#include <stdint.h>
#include <time.h>

#define _PULSE_CODE_MINAVAIL 32

struct sched_param; /* defined by <sched.h>, included first by the caller */

struct _pulse {
    uint16_t type;
    int16_t  subtype;
    int8_t   code;
    uint8_t  zero[3];
    uint32_t value;
    int32_t  scoid;
    int32_t  coid;
    int16_t  pid;
    int16_t  pad[3];
};

int      ChannelCreate(unsigned flags);
int      ChannelDestroy(int chid);
int      ConnectionId(int pid, int chid, unsigned index);
int      MsgReceivePulse(int chid, void *pulse, size_t bytes, void *info);
int      SchedSet(int pid, int tid, int policy, const struct sched_param *param);
uint64_t ClockCycles(void);

#endif /* RTSCOPE_SHIM_SYS_NEUTRINO_H */
