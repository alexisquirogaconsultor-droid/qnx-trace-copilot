/*
 * pulse_drop.c - timer pulses silently dropped by an undersized pulse pool.
 *
 * What QNX 8 really does (measured on SDP 8.0, see README):
 *  - Pulses are normally queued, not overwritten: "timer overruns occur only
 *    for signals" (timer_getoverrun()).
 *  - A channel created with ChannelCreatePulsePool() has a fixed pool. When
 *    the pool is empty and the owner set _NTO_CHO_CUSTOM_EVENT with a
 *    SIGEV_NONE event, kernel-generated pulses (timers, interrupts) are
 *    dropped silently. A user MsgSendPulse() instead fails with EAGAIN.
 *    Without _NTO_CHO_CUSTOM_EVENT the owner is SIGKILLed.
 *
 * A periodic timer (PERIOD_US) delivers SIGEV_PULSE to the channel. Every
 * FLUSH_EVERY ticks the consumer does a FLUSH_MS "log flush", during which
 * ~FLUSH_MS*1000/PERIOD_US pulses queue up. A pool of POOL pulses is too
 * small, so ticks vanish. The consumer counts the ticks it saw against
 * the ticks the clock says must have fired.
 *
 * Fix (QTC_FIX_PULSE_POOL): size the pool above the worst-case backlog the
 * copilot measured in the trace (peak pulses queued while not receiving).
 */
#include "qtc_demo.h"

#ifndef QTC_FIX_PULSE_POOL
#define QTC_FIX_PULSE_POOL 0
#endif
#ifndef POOL
#define POOL (QTC_FIX_PULSE_POOL ? 64 : 8)
#endif
#ifndef PERIOD_US
#define PERIOD_US 2000
#endif
#ifndef RUN_TICKS
#define RUN_TICKS 300
#endif
#ifndef FLUSH_EVERY
#define FLUSH_EVERY 60
#endif
#ifndef FLUSH_MS
#define FLUSH_MS 40
#endif
#define CODE_TICK (_PULSE_CODE_MINAVAIL + 1)

int main(void) {
    struct nto_channel_config cfg;
    memset(&cfg, 0, sizeof cfg);
    SIGEV_NONE_INIT(&cfg.event);        /* drop silently when the pool is empty */
    cfg.num_pulses = POOL;
    cfg.rearm_threshold = 0;
    cfg.options = _NTO_CHO_CUSTOM_EVENT;
    int chid = ChannelCreatePulsePool(_NTO_CHF_PRIVATE, &cfg);
    if (chid == -1) qtc_die("ChannelCreatePulsePool");
    int coid = ConnectAttach(0, 0, chid, _NTO_SIDE_CHANNEL, 0);
    if (coid == -1) qtc_die("ConnectAttach");
    qtc_set_prio(10);

    struct sigevent ev;
    SIGEV_PULSE_INIT(&ev, coid, 10, CODE_TICK, 0);
    SIGEV_MAKE_UPDATEABLE(&ev);
    if (MsgRegisterEvent(&ev, coid) == -1) qtc_die("MsgRegisterEvent");
    timer_t tid;
    if (timer_create(CLOCK_MONOTONIC, &ev, &tid) == -1) qtc_die("timer_create");
    struct itimerspec its = { { 0, PERIOD_US * 1000L }, { 0, PERIOD_US * 1000L } };
    qtc_mark("PULSE_POOL size=%d period_us=%d flush_every=%d flush_ms=%d",
             POOL, PERIOD_US, FLUSH_EVERY, FLUSH_MS);
    uint64_t t0 = qtc_now_ns();
    if (timer_settime(tid, 0, &its, NULL) == -1) qtc_die("timer_settime");

    int received = 0;
    while (received < RUN_TICKS) {
        struct _pulse p;
        if (MsgReceivePulse(chid, &p, sizeof p, NULL) == -1) qtc_die("MsgReceivePulse");
        if (p.code != CODE_TICK) continue;
        received++;
        uint64_t expected_now = (qtc_now_ns() - t0) / (PERIOD_US * 1000ull);
        if (received % FLUSH_EVERY == 0) {
            qtc_mark("FLUSH tick=%d expected=%llu", received, (unsigned long long)expected_now);
            qtc_burn_ms(FLUSH_MS);
        }
    }
    uint64_t elapsed = qtc_now_ns() - t0;
    timer_delete(tid);
    unsigned long long expected = elapsed / (PERIOD_US * 1000ull);
    qtc_mark("PULSE_RESULT received=%d expected=%llu lost=%lld elapsed_us=%llu pool=%d",
             received, expected, (long long)expected - received,
             (unsigned long long)(elapsed / 1000), POOL);
    return 0;
}
