/* Applied by qnx-trace-copilot.
 * Finding: ipc_priority_inversion - a prio-40 client waited on a server that
 * stayed at prio 10 because its channel was created with
 * _NTO_CHF_FIXED_PRIORITY, so a prio-15 thread starved the server.
 * This copy creates the channel with default flags: QNX client-driven
 * priority inheritance through messages is back on.
 */
#define QTC_FIX_MSG_PRIO_INHERIT 1

/*
 * ipc_prio_inversion.c - priority inversion through QNX message passing.
 *
 * A server thread (prio 10) owns a channel created with
 * _NTO_CHF_FIXED_PRIORITY, which suppresses QNX's client-driven priority
 * inheritance: "Receiving threads won't change their priorities to those
 * of the sending threads" (ChannelCreate(), QNX SDP 8.0 C Library Ref).
 *
 *   Low  client (prio 10) sends a request that costs WORK_MS of CPU.
 *   High client (prio 40) sends while the server is busy with Low.
 *   Mid  thread (prio 15) burns BURN_MS of CPU and starves the server.
 *
 * High sits SEND/REPLY-blocked for roughly BURN_MS. Same bug class as a
 * semaphore inversion, but through MsgSend/MsgReceive/MsgReply.
 *
 * Fix (QTC_FIX_MSG_PRIO_INHERIT): create the channel without
 * _NTO_CHF_FIXED_PRIORITY, the QNX default, so the server runs requests at
 * the sender's priority. Whether QNX 8 also boosts a busy server when a
 * higher-priority client is SEND-blocked on it is measured, not assumed:
 * the trace records the server's priority at every scheduling event.
 */
#include "qtc_demo.h"

#ifndef QTC_FIX_MSG_PRIO_INHERIT
#define QTC_FIX_MSG_PRIO_INHERIT 0
#endif
#ifndef WORK_MS
#define WORK_MS 100
#endif
#ifndef BURN_MS
#define BURN_MS 1500
#endif

typedef struct { uint16_t type; uint16_t who; } req_t;
static int g_chid, g_coid;
static volatile int g_low_in_server, g_high_sent;

static void *server(void *a) {
    (void)a;
    qtc_set_prio(10);
    for (;;) {
        req_t r;
        struct _msg_info info;
        int rcvid = MsgReceive(g_chid, &r, sizeof r, &info);
        if (rcvid <= 0) continue;
        if (r.who == 1) g_low_in_server = 1;
        qtc_mark("SRV_BEGIN who=%s sender_prio=%d", r.who == 1 ? "low" : "high", info.priority);
        qtc_burn_ms(WORK_MS);
        qtc_mark("SRV_END who=%s", r.who == 1 ? "low" : "high");
        MsgReply(rcvid, 0, NULL, 0);
    }
    return NULL;
}
static void call(int who, const char *name) {
    req_t r = { 1, (uint16_t)who };
    uint64_t t0 = qtc_now_ns();
    if (MsgSend(g_coid, &r, sizeof r, NULL, 0) == -1) qtc_die("MsgSend");
    qtc_mark("CLIENT_DONE who=%s wait_us=%llu", name,
             (unsigned long long)((qtc_now_ns() - t0) / 1000));
}
static void *low(void *a) { (void)a; qtc_set_prio(10); call(1, "low"); return NULL; }
static void *high(void *a) {
    (void)a; qtc_set_prio(40);
    while (!g_low_in_server) qtc_sleep_ms(1);
    qtc_sleep_ms(10);
    g_high_sent = 1;
    call(2, "high");
    return NULL;
}
static void *mid(void *a) {
    (void)a; qtc_set_prio(15);
    while (!g_high_sent) qtc_sleep_ms(1);
    qtc_mark("MID_BURN ms=%d", BURN_MS);
    qtc_burn_ms(BURN_MS);
    qtc_mark("MID_DONE");
    return NULL;
}
int main(void) {
    pthread_t s, l, h, m;
    unsigned flags = QTC_FIX_MSG_PRIO_INHERIT ? 0u : _NTO_CHF_FIXED_PRIORITY;
    g_chid = ChannelCreate(flags);
    if (g_chid == -1) qtc_die("ChannelCreate");
    g_coid = ConnectAttach(0, 0, g_chid, _NTO_SIDE_CHANNEL, 0);
    if (g_coid == -1) qtc_die("ConnectAttach");
    fprintf(stderr, "ipc_prio_inversion: channel flags=0x%x (Low=10 Mid=15 High=40, server=10)\n", flags);
    pthread_create(&s, NULL, server, NULL);
    qtc_sleep_ms(10);
    pthread_create(&h, NULL, high, NULL);
    pthread_create(&m, NULL, mid, NULL);
    pthread_create(&l, NULL, low, NULL);
    pthread_join(l, NULL);
    pthread_join(h, NULL);
    pthread_join(m, NULL);
    fprintf(stderr, "ipc_prio_inversion: finished\n");
    return 0;
}
