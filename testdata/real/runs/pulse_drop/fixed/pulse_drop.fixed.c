/* Applied by qnx-trace-copilot.
 * Finding: pulse_dropped - MsgSendPulse() failed with EAGAIN: the channel's
 * private pulse pool ran dry. Peak backlog measured in the trace: 32.
 * This copy sizes the pool at 64 (power of two >= 2x the peak).
 */
#define QTC_FIX_PULSE_POOL 1
#define POOL 64

/*
 * pulse_drop.c - pulses lost to an exhausted private pulse pool.
 *
 * What QNX 8.0 really does (measured on SDP 8.0 / QEMU, see README):
 *  - Pulses are queued, not overwritten ("timer overruns occur only for
 *    signals", timer_getoverrun()). A periodic timer pulse into a pool of 8
 *    with a 20-pulse backlog was NOT dropped in our probe.
 *  - ChannelCreatePulsePool() gives a channel a fixed pool. With
 *    _NTO_CHO_CUSTOM_EVENT + SIGEV_NONE, MsgSendPulse() into an empty pool
 *    fails with EAGAIN. Without a custom event the owner is SIGKILLed.
 *
 * Real-world bug reproduced here: a sensor producer (prio 20) posts bursts
 * with MsgSendPulse() and, like much production code, does not act on the
 * return value. The consumer (prio 10) needs CONSUME_US per pulse, the pool
 * holds POOL pulses, so part of every burst is lost. The demo counts
 * failures only to report them; the kernel trace shows each failed call.
 *
 * Fix (QTC_FIX_PULSE_POOL): size the pool above the worst-case backlog that
 * the copilot measured in the trace (peak pulses queued, not yet received).
 */
#include "qtc_demo.h"

#ifndef QTC_FIX_PULSE_POOL
#define QTC_FIX_PULSE_POOL 0
#endif
#ifndef POOL
#define POOL (QTC_FIX_PULSE_POOL ? 64 : 8)
#endif
#ifndef BURSTS
#define BURSTS 4
#endif
#ifndef BURST_LEN
#define BURST_LEN 32
#endif
#ifndef CONSUME_US
#define CONSUME_US 500
#endif
#define CODE_SENSOR (_PULSE_CODE_MINAVAIL + 1)
#define CODE_STOP (_PULSE_CODE_MINAVAIL + 2)

static int g_chid, g_coid;
static volatile int g_received, g_last_seq = -1, g_gaps;

static void *consumer(void *a) {
    (void)a;
    qtc_set_prio(10);
    for (;;) {
        struct _pulse p;
        if (MsgReceivePulse(g_chid, &p, sizeof p, NULL) == -1) qtc_die("MsgReceivePulse");
        if (p.code == CODE_STOP) break;
        if (p.code != CODE_SENSOR) continue;
        int seq = p.value.sival_int;
        if (seq != g_last_seq + 1) g_gaps += seq - g_last_seq - 1;
        g_last_seq = seq;
        g_received++;
        uint64_t end = qtc_now_ns() + CONSUME_US * 1000ull;
        while (qtc_now_ns() < end) { }
    }
    return NULL;
}
int main(void) {
    struct nto_channel_config cfg;
    memset(&cfg, 0, sizeof cfg);
    SIGEV_NONE_INIT(&cfg.event);
    cfg.num_pulses = POOL;
    cfg.options = _NTO_CHO_CUSTOM_EVENT;
    g_chid = ChannelCreatePulsePool(_NTO_CHF_PRIVATE, &cfg);
    if (g_chid == -1) qtc_die("ChannelCreatePulsePool");
    g_coid = ConnectAttach(0, 0, g_chid, _NTO_SIDE_CHANNEL, 0);
    if (g_coid == -1) qtc_die("ConnectAttach");
    qtc_mark("PULSE_POOL size=%d bursts=%d burst_len=%d consume_us=%d",
             POOL, BURSTS, BURST_LEN, CONSUME_US);
    qtc_set_prio(20);
    pthread_t c;
    pthread_create(&c, NULL, consumer, NULL);
    qtc_sleep_ms(10);
    int sent = 0, failed = 0;
    for (int b = 0; b < BURSTS; b++) {
        for (int i = 0; i < BURST_LEN; i++) {
            /* production bug: the result is not acted on (only counted) */
            if (MsgSendPulse(g_coid, 10, CODE_SENSOR, sent) == -1) failed++;
            sent++;
        }
        qtc_sleep_ms(50); /* consumer drains between bursts */
    }
    while (MsgSendPulse(g_coid, 10, CODE_STOP, 0) == -1) qtc_sleep_ms(5);
    pthread_join(c, NULL);
    qtc_mark("PULSE_RESULT sent=%d received=%d lost=%d send_failed_eagain=%d seq_gaps=%d pool=%d",
             sent, g_received, sent - g_received, failed, g_gaps, POOL);
    return 0;
}
