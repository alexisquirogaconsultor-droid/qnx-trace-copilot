/*
 * missed_deadline.c
 *
 * Deliberate periodic deadline miss on QNX 8.0, for qnx-trace-copilot demos.
 * Build with qcc from QNX SDP 8.0 (see Makefile).
 *
 * A thread wakes every PERIOD_MS. Most jobs do light work and finish on
 * time; every OVERRUN_EVERY-th job burns more than one period so the
 * absolute wakeup is late. The program logs DEADLINE_START / DEADLINE_DONE
 * / DEADLINE_MISS lines on stderr (the host analyzer also understands
 * matching USER events once TraceEvent() hooks are added after the SDP
 * headers are available).
 *
 * Uses CLOCK_MONOTONIC + TIMER_ABSTIME so the period does not drift by
 * the duration of the work itself (the overrun is still visible as a
 * missed absolute deadline).
 */

#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#ifndef PERIOD_MS
#define PERIOD_MS 10
#endif
#ifndef LIGHT_MS
#define LIGHT_MS 2
#endif
#ifndef HEAVY_MS
#define HEAVY_MS 18
#endif
#ifndef OVERRUN_EVERY
#define OVERRUN_EVERY 8
#endif
#ifndef JOBS
#define JOBS 24
#endif

static void die(const char *what) {
    fprintf(stderr, "missed_deadline: %s: %s\n", what, strerror(errno));
    exit(1);
}

static void set_prio(int prio) {
    struct sched_param sp;
    memset(&sp, 0, sizeof(sp));
    sp.sched_priority = prio;
    if (pthread_setschedparam(pthread_self(), SCHED_RR, &sp) != 0) {
        die("pthread_setschedparam (need privilege / run as root on QNX)");
    }
}

static void burn_ms(unsigned ms) {
    struct timespec start, now;
    clock_gettime(CLOCK_MONOTONIC, &start);
    for (;;) {
        clock_gettime(CLOCK_MONOTONIC, &now);
        long elapsed = (long)(now.tv_sec - start.tv_sec) * 1000L
            + (now.tv_nsec - start.tv_nsec) / 1000000L;
        if (elapsed >= (long)ms) {
            break;
        }
    }
}

static long diff_ns(const struct timespec *end, const struct timespec *start) {
    return (long)(end->tv_sec - start->tv_sec) * 1000000000L
        + (end->tv_nsec - start->tv_nsec);
}

int main(void) {
    struct timespec next;
    const long period_ns = (long)PERIOD_MS * 1000000L;
    int i;
    int misses = 0;

    set_prio(30);
    if (clock_gettime(CLOCK_MONOTONIC, &next) != 0) {
        die("clock_gettime");
    }

    fprintf(stderr,
            "missed_deadline: period=%d ms light=%d ms heavy=%d ms every %d jobs, %d jobs\n",
            PERIOD_MS, LIGHT_MS, HEAVY_MS, OVERRUN_EVERY, JOBS);

    for (i = 1; i <= JOBS; i++) {
        next.tv_nsec += period_ns;
        while (next.tv_nsec >= 1000000000L) {
            next.tv_sec += 1;
            next.tv_nsec -= 1000000000L;
        }
        if (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL) != 0) {
            die("clock_nanosleep");
        }

        fprintf(stderr, "DEADLINE_START pid:%d tid:1 period_ns:%ld job:%d\n",
                (int)getpid(), period_ns, i);

        if ((i % OVERRUN_EVERY) == 0) {
            burn_ms(HEAVY_MS);
        } else {
            burn_ms(LIGHT_MS);
        }

        {
            struct timespec now;
            long overdue;
            clock_gettime(CLOCK_MONOTONIC, &now);
            overdue = diff_ns(&now, &next);
            if (overdue > period_ns) {
                misses++;
                fprintf(stderr,
                        "DEADLINE_MISS pid:%d tid:1 overdue_ns:%ld job:%d\n",
                        (int)getpid(), overdue - period_ns, i);
            } else {
                fprintf(stderr, "DEADLINE_DONE pid:%d tid:1 job:%d\n",
                        (int)getpid(), i);
            }
        }
    }

    fprintf(stderr, "missed_deadline: finished, misses=%d\n", misses);
    return misses > 0 ? 0 : 1;
}
