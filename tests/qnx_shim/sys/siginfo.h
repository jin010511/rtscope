/* Compile-check shim for QNX 8.0 <sys/siginfo.h> — signature check only.
 * See tests/qnx_shim/README.md.  Not a QNX header, not a QNX implementation. */
#ifndef RTSCOPE_SHIM_SYS_SIGINFO_H
#define RTSCOPE_SHIM_SYS_SIGINFO_H

/* QNX defines struct sigevent here; on the host libc it lives in <signal.h>.
 * Included so `struct sigevent event;` is a complete type in the checked code. */
#include <signal.h>

#define SIGEV_PULSE_PRIO_INHERIT 0

/* QNX: SIGEV_PULSE_INIT(&event, coid, priority, code, value).
 * The shim checks the argument count and nothing else: the fields it would set
 * (sigev_coid, sigev_code, sigev_priority) are QNX extensions of
 * `struct sigevent` that the host libc does not have. */
#define SIGEV_PULSE_INIT(event, coid, priority, code, value) \
    do {                                                     \
        (void)(event);                                       \
        (void)(coid);                                        \
        (void)(priority);                                    \
        (void)(code);                                        \
        (void)(value);                                       \
    } while (0)

#endif /* RTSCOPE_SHIM_SYS_SIGINFO_H */
