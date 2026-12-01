/* Applied by qnx-trace-copilot.
 * Finding: a high-priority thread blocked on a semaphore (THSEM) while a
 * medium-priority thread ran — classic inversion. Semaphores do not inherit
 * priority on QNX; pthread mutexes with PTHREAD_PRIO_INHERIT do.
 * This copy enables that mutex path; the bug version is unchanged.
 */
#define QTC_FIX_PRIO_INHERIT_MUTEX 1

/*
 * priority_inversion.c
 *
 * Deliberate priority inversion on QNX 8.0, for qnx-trace-copilot demos.
 * Build on a QNX SDP 8.0 host with qcc (see Makefile). Not a host Linux demo.
 *
 * Three threads share a lock. By default that lock is a semaphore (NOT a
 * mutex). QNX mutexes implement priority inheritance; semaphores do not.
 * See "Detecting priority inversion" in the QNX SDP 8.0 IDE User's Guide
 * and "Priority inheritance" in Getting Started with the QNX OS.
 *
 *   Low  (prio 10) holds the lock and is then preempted.
 *   High (prio 40) tries to take the same lock and blocks (THSEM).
 *   Mid  (prio 15) burns CPU, so Low cannot release the lock.
 *
 * After Mid stops, Low releases, High runs. Capture a wide tracelogger
 * file while this runs to feed the host analyzer.
 *
 * The copilot "detect -> fix -> prove" loop copies this file and defines
 * QTC_FIX_PRIO_INHERIT_MUTEX, which switches the lock to a pthread mutex
 * with PTHREAD_PRIO_INHERIT so Mid can no longer starve the boosted Low.
 */

#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#ifndef QTC_FIX_PRIO_INHERIT_MUTEX
#define QTC_FIX_PRIO_INHERIT_MUTEX 0
#endif

#if !QTC_FIX_PRIO_INHERIT_MUTEX
#include <semaphore.h>
#endif

#ifndef HOLD_MS
#define HOLD_MS 400
#endif
#ifndef BURN_MS
#define BURN_MS 1500
#endif

#if QTC_FIX_PRIO_INHERIT_MUTEX
static pthread_mutex_t g_lock;
#else
static sem_t g_lock;
#endif
static volatile int g_hold;
static volatile int g_high_got_lock;

static void die(const char *what) {
    fprintf(stderr, "priority_inversion: %s: %s\n", what, strerror(errno));
    exit(1);
}

static void lock_init(void) {
#if QTC_FIX_PRIO_INHERIT_MUTEX
    pthread_mutexattr_t attr;
    if (pthread_mutexattr_init(&attr) != 0) {
        die("pthread_mutexattr_init");
    }
    if (pthread_mutexattr_setprotocol(&attr, PTHREAD_PRIO_INHERIT) != 0) {
        die("pthread_mutexattr_setprotocol(PTHREAD_PRIO_INHERIT)");
    }
    if (pthread_mutex_init(&g_lock, &attr) != 0) {
        die("pthread_mutex_init");
    }
    pthread_mutexattr_destroy(&attr);
#else
    if (sem_init(&g_lock, 0, 1) != 0) {
        die("sem_init");
    }
#endif
}

static void lock_take(void) {
#if QTC_FIX_PRIO_INHERIT_MUTEX
    if (pthread_mutex_lock(&g_lock) != 0) {
        die("pthread_mutex_lock");
    }
#else
    if (sem_wait(&g_lock) != 0) {
        die("sem_wait");
    }
#endif
}

static void lock_give(void) {
#if QTC_FIX_PRIO_INHERIT_MUTEX
    if (pthread_mutex_unlock(&g_lock) != 0) {
        die("pthread_mutex_unlock");
    }
#else
    if (sem_post(&g_lock) != 0) {
        die("sem_post");
    }
#endif
}

static void lock_fini(void) {
#if QTC_FIX_PRIO_INHERIT_MUTEX
    pthread_mutex_destroy(&g_lock);
#else
    sem_destroy(&g_lock);
#endif
}

static void set_prio(int policy, int prio) {
    struct sched_param sp;
    memset(&sp, 0, sizeof(sp));
    sp.sched_priority = prio;
    if (pthread_setschedparam(pthread_self(), policy, &sp) != 0) {
        die("pthread_setschedparam");
    }
}

static void sleep_ms(unsigned ms) {
    struct timespec ts;
    ts.tv_sec = ms / 1000u;
    ts.tv_nsec = (long)(ms % 1000u) * 1000000L;
    while (nanosleep(&ts, &ts) == -1 && errno == EINTR) {
        /* retry remaining time */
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

static void *low_fn(void *arg) {
    (void)arg;
    set_prio(SCHED_RR, 10);
    fprintf(stderr, "low: taking lock\n");
    lock_take();
    g_hold = 1;
    fprintf(stderr, "low: holding lock for %d ms (will be preempted)\n", HOLD_MS);
    sleep_ms(HOLD_MS);
    fprintf(stderr, "low: releasing lock\n");
    lock_give();
    return NULL;
}

static void *high_fn(void *arg) {
    (void)arg;
    set_prio(SCHED_RR, 40);
    /* Wait until Low actually holds the lock, otherwise High may take it first. */
    while (!g_hold) {
        sleep_ms(1);
    }
    fprintf(stderr, "high: waiting on lock\n");
    lock_take();
    g_high_got_lock = 1;
    fprintf(stderr, "high: got lock — wait window should be over\n");
    lock_give();
    return NULL;
}

static void *mid_fn(void *arg) {
    (void)arg;
    set_prio(SCHED_RR, 15);
    while (!g_hold) {
        sleep_ms(1);
    }
    /* Give High a moment to block on the lock before Mid starts burning. */
    sleep_ms(20);
    fprintf(stderr, "mid: burning CPU for %d ms at prio 15\n", BURN_MS);
    burn_ms(BURN_MS);
    fprintf(stderr, "mid: done burning\n");
    return NULL;
}

int main(void) {
    pthread_t low, high, mid;

    lock_init();
#if QTC_FIX_PRIO_INHERIT_MUTEX
    fprintf(stderr,
            "priority_inversion: starting (Low=10, Mid=15, High=40, "
            "mutex PTHREAD_PRIO_INHERIT)\n");
#else
    fprintf(stderr,
            "priority_inversion: starting (Low=10, Mid=15, High=40, semaphore)\n");
#endif

    if (pthread_create(&low, NULL, low_fn, NULL) != 0) {
        die("pthread_create low");
    }
    if (pthread_create(&high, NULL, high_fn, NULL) != 0) {
        die("pthread_create high");
    }
    if (pthread_create(&mid, NULL, mid_fn, NULL) != 0) {
        die("pthread_create mid");
    }
    pthread_join(low, NULL);
    pthread_join(high, NULL);
    pthread_join(mid, NULL);
    lock_fini();

    if (!g_high_got_lock) {
        fprintf(stderr, "priority_inversion: high never got the lock\n");
        return 1;
    }
    fprintf(stderr, "priority_inversion: finished\n");
    return 0;
}
