/* qtc_demo.h - small helpers shared by the qnx-trace-copilot QNX demos.
 * QNX SDP 8.0 only (uses sys/neutrino.h and sys/trace.h). */
#ifndef QTC_DEMO_H
#define QTC_DEMO_H
#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <sys/trace.h>
#include <time.h>
#include <unistd.h>

#define QTC_UEV 77 /* USREVENT code for demo markers */

static inline void qtc_die(const char *what) {
    fprintf(stderr, "demo: %s: %s\n", what, strerror(errno));
    exit(1);
}
static inline void qtc_set_prio(int prio) {
    struct sched_param sp;
    memset(&sp, 0, sizeof(sp));
    sp.sched_priority = prio;
    int rc = pthread_setschedparam(pthread_self(), SCHED_RR, &sp);
    if (rc != 0) { errno = rc; qtc_die("pthread_setschedparam"); }
}
static inline uint64_t qtc_now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}
static inline void qtc_sleep_ms(unsigned ms) {
    struct timespec ts = { (time_t)(ms / 1000u), (long)(ms % 1000u) * 1000000L };
    while (nanosleep(&ts, &ts) == -1 && errno == EINTR) { }
}
static inline void qtc_burn_ms(unsigned ms) {
    uint64_t end = qtc_now_ns() + (uint64_t)ms * 1000000ull;
    while (qtc_now_ns() < end) { }
}
/* Marker on stderr and as a USREVENT string in the kernel trace. */
static inline void qtc_mark(const char *fmt, ...) {
    char buf[200];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof buf, fmt, ap);
    va_end(ap);
    fprintf(stderr, "%s\n", buf);
    (void)trace_logf(QTC_UEV, "%s", buf);
}
#endif
