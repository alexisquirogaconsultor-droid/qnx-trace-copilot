/* Applied by qnx-trace-copilot.
 * Finding: ipc_deadlock - two servers MsgSend() to each other and ended up
 * SEND-blocked on each other forever (a cycle in the wait-for graph).
 * QNX rule: messages flow down a send hierarchy; the lower server notifies
 * upward with a non-blocking pulse instead of a blocking MsgSend().
 */
#define QTC_FIX_SEND_HIERARCHY 1

/*
 * ipc_deadlock.c - a real QNX message-passing deadlock (SEND/REPLY cycle).
 *
 * Two servers, A and B, each own a channel and a single receive thread.
 * Each forwards client requests to the other with a blocking MsgSend().
 * Client 1 sends to A, client 2 sends to B at the same moment:
 *
 *   client1 --MsgSend--> A --MsgSend--> B   (B is not receiving: SEND-blocked)
 *   client2 --MsgSend--> B --MsgSend--> A   (A is not receiving: SEND-blocked)
 *
 * A waits for B and B waits for A: both SEND-blocked forever, both clients
 * REPLY-blocked forever. This violates the QNX "send hierarchy" rule
 * (messages must only flow one way between servers). A barrier makes the
 * race deterministic for the demo. A watchdog ends the process after
 * WATCHDOG_MS so the capture terminates.
 *
 * Fix (QTC_FIX_SEND_HIERARCHY): B is lower in the hierarchy and must never
 * MsgSend() up to A. It notifies A with a non-blocking pulse instead.
 */
#include "qtc_demo.h"

#ifndef QTC_FIX_SEND_HIERARCHY
#define QTC_FIX_SEND_HIERARCHY 0
#endif
#ifndef WATCHDOG_MS
#define WATCHDOG_MS 1500
#endif

enum { REQ_CLIENT = 1, REQ_PEER = 2, PULSE_PEER = 5 };
typedef struct { uint16_t type; uint16_t sub; int32_t from; } qmsg_t;

static int chA, chB, coA, coB; /* coA: connection to A's channel */
static pthread_barrier_t g_race;
static volatile int g_done[2];
static volatile uint64_t g_rtt_ns[2];

static void serve(const char *name, int chid, int peer_coid, int is_b) {
    qtc_set_prio(12);
    for (;;) {
        struct _pulse pmsg;
        qmsg_t m;
        union { qmsg_t m; struct _pulse p; } u;
        int rcvid = MsgReceive(chid, &u, sizeof u, NULL);
        if (rcvid == -1) qtc_die("MsgReceive");
        if (rcvid == 0) { /* pulse */
            pmsg = u.p;
            qtc_mark("IPC_PULSE server=%s code=%d", name, pmsg.code);
            continue;
        }
        m = u.m;
        if (m.type == REQ_PEER) { MsgReply(rcvid, 0, NULL, 0); continue; }
        /* client request: forward to the peer server */
        pthread_barrier_wait(&g_race);
        qmsg_t fwd = { REQ_PEER, 0, chid };
#if QTC_FIX_SEND_HIERARCHY
        if (is_b) {
            /* lower server: never MsgSend up the hierarchy */
            if (MsgSendPulse(peer_coid, -1, PULSE_PEER, chid) == -1) qtc_die("MsgSendPulse");
        } else
#endif
        {
            (void)is_b;
            qtc_mark("IPC_FORWARD server=%s -> peer (MsgSend)", name);
            if (MsgSend(peer_coid, &fwd, sizeof fwd, NULL, 0) == -1) qtc_die("MsgSend peer");
        }
        MsgReply(rcvid, 0, NULL, 0);
    }
}
static void *server_a(void *a) { (void)a; serve("A", chA, coB, 0); return NULL; }
static void *server_b(void *a) { (void)a; serve("B", chB, coA, 1); return NULL; }

static void *client(void *arg) {
    int idx = (int)(intptr_t)arg;
    qtc_set_prio(20);
    int coid = idx == 0 ? coA : coB;
    qmsg_t m = { REQ_CLIENT, 0, idx };
    qtc_mark("IPC_CLIENT_SEND client=%d server=%s", idx + 1, idx == 0 ? "A" : "B");
    uint64_t t0 = qtc_now_ns();
    if (MsgSend(coid, &m, sizeof m, NULL, 0) == -1) qtc_die("MsgSend client");
    g_rtt_ns[idx] = qtc_now_ns() - t0;
    g_done[idx] = 1;
    qtc_mark("IPC_CLIENT_DONE client=%d rtt_us=%llu", idx + 1,
             (unsigned long long)(g_rtt_ns[idx] / 1000));
    return NULL;
}

int main(void) {
    pthread_t sa, sb, c1, c2;
    chA = ChannelCreate(0);
    chB = ChannelCreate(0);
    if (chA == -1 || chB == -1) qtc_die("ChannelCreate");
    coA = ConnectAttach(0, 0, chA, _NTO_SIDE_CHANNEL, 0);
    coB = ConnectAttach(0, 0, chB, _NTO_SIDE_CHANNEL, 0);
    if (coA == -1 || coB == -1) qtc_die("ConnectAttach");
    pthread_barrier_init(&g_race, NULL, 2);
    fprintf(stderr, "ipc_deadlock: start (fix=%d)\n", QTC_FIX_SEND_HIERARCHY);
    pthread_create(&sa, NULL, server_a, NULL);
    pthread_create(&sb, NULL, server_b, NULL);
    qtc_sleep_ms(20);
    pthread_create(&c1, NULL, client, (void *)(intptr_t)0);
    pthread_create(&c2, NULL, client, (void *)(intptr_t)1);
    uint64_t t0 = qtc_now_ns();
    while (!(g_done[0] && g_done[1]) && qtc_now_ns() - t0 < (uint64_t)WATCHDOG_MS * 1000000ull)
        qtc_sleep_ms(5);
    if (!(g_done[0] && g_done[1])) {
        qtc_mark("IPC_DEADLOCK watchdog=%dms client1_done=%d client2_done=%d",
                 WATCHDOG_MS, g_done[0], g_done[1]);
        _exit(3);
    }
    qtc_sleep_ms(50); /* let server A log B's pulse */
    fprintf(stderr, "ipc_deadlock: both clients done rtt1_us=%llu rtt2_us=%llu\n",
            (unsigned long long)(g_rtt_ns[0] / 1000), (unsigned long long)(g_rtt_ns[1] / 1000));
    return 0;
}
