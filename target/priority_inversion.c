/*
 * priority_inversion.c
 *
 * Deliberate priority inversion on QNX 8.0, for qnx-trace-copilot demos.
 * Build on a QNX SDP 8.0 host with qcc (see Makefile). Not a host Linux demo.
 *
 * Three threads share a semaphore (NOT a mutex). QNX mutexes implement
 * priority inheritance; semaphores do not. See "Detecting priority inversion"
 * in the QNX SDP 8.0 IDE User's Guide and "Priority inheritance" in
 * Getting Started with the QNX OS.
 *
 *   Low  (prio 10) holds the semaphore and is then preempted.
 *   High (prio 40) tries to take the same semaphore and blocks (THSEM).
 *   Mid  (prio 15) burns CPU, so Low cannot release the semaphore.
 *
 * After a few seconds Mid stops, Low releases, High runs. Capture a wide
 * tracelogger file while this runs to feed the host analyzer.
 */

#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <semaphore.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#ifndef HOLD_MS
#define HOLD_MS 400
#endif
#ifndef BURN_MS
#define BURN_MS 1500
#endif

static sem_t g_sem;
static volatile int g_hold;
static volatile int g_high_got_lock;

static void die(const char *what) {
    fprintf(stderr, "priority_inversion: %s: %s\n", what, strerror(errno));
    exit(1);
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
    fprintf(stderr, "low: taking semaphore\n");
    if (sem_wait(&g_sem) != 0) {
        die("low sem_wait");
    }
    g_hold = 1;
    fprintf(stderr, "low: holding semaphore for %d ms (will be preempted)\n", HOLD_MS);
    sleep_ms(HOLD_MS);
    fprintf(stderr, "low: releasing semaphore\n");
    if (sem_post(&g_sem) != 0) {
        die("low sem_post");
    }
    return NULL;
}

static void *high_fn(void *arg) {
    (void)arg;
    set_prio(SCHED_RR, 40);
    /* Wait until Low actually holds the semaphore, otherwise High may take it first. */
    while (!g_hold) {
        sleep_ms(1);
    }
    fprintf(stderr, "high: waiting on semaphore (expect inversion)\n");
    if (sem_wait(&g_sem) != 0) {
        die("high sem_wait");
    }
    g_high_got_lock = 1;
    fprintf(stderr, "high: got semaphore — inversion window should be over\n");
    if (sem_post(&g_sem) != 0) {
        die("high sem_post");
    }
    return NULL;
}

static void *mid_fn(void *arg) {
    (void)arg;
    set_prio(SCHED_RR, 15);
    while (!g_hold) {
        sleep_ms(1);
    }
    /* Give High a moment to block on the semaphore before Mid starts burning. */
    sleep_ms(20);
    fprintf(stderr, "mid: burning CPU for %d ms at prio 15\n", BURN_MS);
    burn_ms(BURN_MS);
    fprintf(stderr, "mid: done burning\n");
    return NULL;
}

int main(void) {
    pthread_t low, high, mid;

    if (sem_init(&g_sem, 0, 1) != 0) {
        die("sem_init");
    }
    fprintf(stderr,
            "priority_inversion: starting (Low=10, Mid=15, High=40, semaphore)\n");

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
    sem_destroy(&g_sem);

    if (!g_high_got_lock) {
        fprintf(stderr, "priority_inversion: high never got the semaphore\n");
        return 1;
    }
    fprintf(stderr, "priority_inversion: finished\n");
    return 0;
}
