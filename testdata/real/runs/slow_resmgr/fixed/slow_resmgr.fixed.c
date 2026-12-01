/* Applied by qnx-trace-copilot.
 * Finding: ipc_send_blocked - a high-priority client was SEND-queued behind
 * slow requests on a single-threaded resource manager.
 * This copy runs several receive threads on the channel and drops the iofunc
 * attribute lock around the slow device work (more threads alone would
 * still serialize on that lock).
 */
#define QTC_FIX_RESMGR_POOL 1

/*
 * slow_resmgr.c - a slow QNX resource manager blocks a high-priority client.
 *
 * The child process is a real resource manager (resmgr_attach() on
 * /dev/qtc_slow, iofunc defaults). Its io_read handler simulates a slow
 * device: a "bulk" read (>= 1024 bytes) costs BULK_MS of CPU, a small
 * "status" read costs STATUS_MS. The manager is single-threaded, like many
 * hand-written drivers.
 *
 * The parent process runs two clients on the device:
 *   Low  (prio 10) loops bulk reads (a logger).
 *   High (prio 30) does N_STATUS small status reads every 30 ms and measures
 *   each read() latency. It is SEND-blocked behind Low's bulk read.
 *
 * Fix (QTC_FIX_RESMGR_POOL): N_THREADS receive threads on the same channel,
 * and the slow part of io_read runs with the iofunc attribute unlocked
 * (iofunc_attr_unlock()/iofunc_attr_lock()), because the resmgr layer locks
 * the attribute around each handler and would otherwise still serialize.
 * QNX then serves High on its own thread at High's inherited priority.
 */
#include "qtc_demo.h"
#include <fcntl.h>
#include <signal.h>
#include <sys/iofunc.h>
#include <sys/dispatch.h>
#include <sys/stat.h>
#include <sys/wait.h>

#ifndef QTC_FIX_RESMGR_POOL
#define QTC_FIX_RESMGR_POOL 0
#endif
#ifndef N_THREADS
#define N_THREADS (QTC_FIX_RESMGR_POOL ? 3 : 1)
#endif
#ifndef BULK_MS
#define BULK_MS 200
#endif
#ifndef STATUS_MS
#define STATUS_MS 1
#endif
#ifndef N_STATUS
#define N_STATUS 8
#endif
#define DEV "/dev/qtc_slow"

static resmgr_connect_funcs_t cfuncs;
static resmgr_io_funcs_t iofuncs;
static iofunc_attr_t attr;
static dispatch_t *dpp;

static int io_read(resmgr_context_t *ctp, io_read_t *msg, RESMGR_OCB_T *ocb) {
    int st = iofunc_read_verify(ctp, msg, ocb, NULL);
    if (st != EOK) return st;
    size_t n = msg->i.nbytes;
    unsigned cost = n >= 1024 ? BULK_MS : STATUS_MS;
#if QTC_FIX_RESMGR_POOL
    iofunc_attr_unlock(&attr);   /* don't hold the attr lock across slow I/O */
#endif
    qtc_burn_ms(cost);           /* slow device poll */
#if QTC_FIX_RESMGR_POOL
    iofunc_attr_lock(&attr);
#endif
    static char buf[4096];
    if (n > sizeof buf) n = sizeof buf;
    MsgReply(ctp->rcvid, (long)n, buf, n);
    return _RESMGR_NOREPLY;
}

static void *rm_thread(void *a) {
    (void)a;
    dispatch_context_t *ctp = dispatch_context_alloc(dpp);
    if (!ctp) qtc_die("dispatch_context_alloc");
    for (;;) {
        if ((ctp = dispatch_block(ctp)) == NULL) qtc_die("dispatch_block");
        dispatch_handler(ctp);
    }
    return NULL;
}

static void run_resmgr(void) {
    qtc_set_prio(10);
    dpp = dispatch_create();
    if (!dpp) qtc_die("dispatch_create");
    iofunc_func_init(_RESMGR_CONNECT_NFUNCS, &cfuncs, _RESMGR_IO_NFUNCS, &iofuncs);
    iofuncs.read = io_read;
    iofunc_attr_init(&attr, S_IFCHR | 0666, NULL, NULL);
    resmgr_attr_t rattr;
    memset(&rattr, 0, sizeof rattr);
    rattr.nparts_max = 1;
    rattr.msg_max_size = 4096;
    if (resmgr_attach(dpp, &rattr, DEV, _FTYPE_ANY, 0, &cfuncs, &iofuncs, &attr) == -1)
        qtc_die("resmgr_attach");
    qtc_mark("RESMGR_UP path=%s threads=%d bulk_ms=%d", DEV, N_THREADS, BULK_MS);
    for (int i = 1; i < N_THREADS; i++) {
        pthread_t t;
        pthread_create(&t, NULL, rm_thread, NULL);
    }
    rm_thread(NULL);
}

static volatile int g_stop, g_low_started;

static void *low_client(void *a) {
    (void)a;
    qtc_set_prio(10);
    int fd = open(DEV, O_RDONLY);
    if (fd == -1) qtc_die("open low");
    static char buf[4096];
    while (!g_stop) {
        g_low_started = 1;
        if (read(fd, buf, sizeof buf) < 0) qtc_die("read low");
    }
    close(fd);
    return NULL;
}

static void *high_client(void *a) {
    (void)a;
    qtc_set_prio(30);
    int fd = open(DEV, O_RDONLY);
    if (fd == -1) qtc_die("open high");
    while (!g_low_started) qtc_sleep_ms(1);
    qtc_sleep_ms(50);
    char buf[16];
    uint64_t worst = 0, total = 0;
    for (int i = 0; i < N_STATUS; i++) {
        uint64_t t0 = qtc_now_ns();
        if (read(fd, buf, sizeof buf) < 0) qtc_die("read high");
        uint64_t dt = qtc_now_ns() - t0;
        total += dt;
        if (dt > worst) worst = dt;
        qtc_mark("STATUS_READ i=%d latency_us=%llu", i, (unsigned long long)(dt / 1000));
        qtc_sleep_ms(30);
    }
    qtc_mark("STATUS_RESULT n=%d worst_us=%llu mean_us=%llu threads=%d", N_STATUS,
             (unsigned long long)(worst / 1000), (unsigned long long)(total / N_STATUS / 1000),
             N_THREADS);
    close(fd);
    return NULL;
}

int main(void) {
    pid_t child = fork();
    if (child == -1) qtc_die("fork");
    if (child == 0) { run_resmgr(); _exit(0); }
    struct stat sb;
    for (int i = 0; i < 400 && stat(DEV, &sb) != 0; i++) qtc_sleep_ms(5);
    pthread_t lo, hi;
    pthread_create(&lo, NULL, low_client, NULL);
    pthread_create(&hi, NULL, high_client, NULL);
    pthread_join(hi, NULL);
    g_stop = 1;
    pthread_join(lo, NULL);
    kill(child, SIGTERM);
    waitpid(child, NULL, 0);
    return 0;
}
