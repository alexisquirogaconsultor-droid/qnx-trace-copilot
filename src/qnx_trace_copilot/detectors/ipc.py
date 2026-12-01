"""QNX microkernel IPC detectors: MsgSend/MsgReceive/MsgReply and pulses.

Everything here is reconstructed from a wide-mode (`tracelogger -w`) QNX 8.0
kernel trace decoded by `traceprinter`. The event shapes were taken from real
captures on SDP 8.0 (see testdata/real/ipc/), not from guesses:

* ``KER_CALL`` / ``KER_EXIT`` lines carry no pid/tid. They belong to the
  thread that last went ``THRUNNING`` on that CPU.
* ``KER_CALL CONNECT_ATTACH pid chid`` + ``KER_EXIT coid`` map a connection
  to a channel (``pid:0`` means the caller's own process).
* ``KER_CALL MSG_RECEIVEV chid`` tells which thread receives on a channel.
* ``COMM SND_MESSAGE rcvid pid`` (sender context; ``pid`` is the server
  process) followed by ``THREAD THSEND`` (server busy: queued) or
  ``THREAD THREPLY`` (server got it). ``COMM REC_MESSAGE rcvid`` (server
  context) names the thread that took the message.
* ``KER_EXIT MSG_SEND_PULSE ret_val:-1 errno:11`` is a pulse that the kernel
  refused (EAGAIN: private pulse pool exhausted).

Findings:

``ipc_deadlock``
    A cycle in the wait-for graph of SEND/REPLY-blocked threads (A waits for
    B, B waits for A). Breaks the QNX send-hierarchy rule.
``ipc_priority_inversion``
    A client blocked in SEND/REPLY on a server thread that runs *below* the
    client's priority while an unrelated mid-priority thread runs. On QNX this
    happens when the channel suppresses client-driven priority inheritance
    (``_NTO_CHF_FIXED_PRIORITY``) or the server work is done elsewhere.
``ipc_send_blocked``
    A client queued (``THSEND``) behind other clients' requests on a busy
    server for longer than a threshold: head-of-line blocking, typically a
    single-threaded or lock-serialized resource manager.
``pulse_dropped``
    ``MsgSendPulse()`` calls refused by the kernel, with the peak backlog the
    receiver would have needed to absorb them.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..model import Event, Finding, Trace, _as_int

BLOCKED = {"THSEND", "THREPLY"}
SEND_CALLS = {"MSG_SENDV", "MSG_SENDVNC", "MSG_SENDVS", "MSG_SENDVSNC", "MSG_SEND"}
RECV_CALLS = {"MSG_RECEIVEV", "MSG_RECEIVEPULSEV", "MSG_RECEIVE"}
KERNEL_HELPER_PRIO = 254
CHF_FIXED_PRIORITY = 0x0001
CHF_PULSE_POOL = 0x0100
CHF_PRIVATE = 0x1000
_CHF_NAMES = {
    0x0001: "_NTO_CHF_FIXED_PRIORITY",
    0x0002: "_NTO_CHF_UNBLOCK",
    0x0004: "_NTO_CHF_THREAD_DEATH",
    0x0008: "_NTO_CHF_DISCONNECT",
    0x0100: "_NTO_CHF_PULSE_POOL",
    0x0800: "_NTO_CHF_GLOBAL",
    0x1000: "_NTO_CHF_PRIVATE",
}

Key = tuple[int, int]


def chf_names(flags: int | None) -> str:
    if flags is None:
        return "unknown"
    names = [n for bit, n in sorted(_CHF_NAMES.items()) if flags & bit]
    return "|".join(names) if names else "0 (defaults)"


def _call_name(ev: Event) -> str:
    return ev.event_name.split("/", 1)[0]


@dataclass
class _Thread:
    key: Key
    state: str = "UNKNOWN"
    prio: int | None = None
    # current message transaction
    send_coid: int | None = None
    target: tuple[int, int] | None = None  # (server pid, chid)
    server_pid: int | None = None
    served_by: Key | None = None
    recv_chid: int | None = None
    serving: Key | None = None  # client whose message this server thread holds
    pending_call: tuple[str, dict] | None = None
    wait: "_Wait | None" = None


@dataclass
class _Wait:
    client: Key
    client_prio: int
    start: int
    target: tuple[int, int] | None
    server_pid: int | None
    lines: list[int] = field(default_factory=list)
    send_cycles: int = 0
    reply_cycles: int = 0
    phase: str = "THSEND"
    phase_since: int = 0
    served_by: Key | None = None
    end: int | None = None
    # starvation by a mid-priority runner while the server was runnable below us
    starve_cycles: int = 0
    starvers: dict[Key, int] = field(default_factory=dict)
    starved_heads: dict[Key, int] = field(default_factory=dict)
    server_prios: dict[Key, set[int]] = field(default_factory=dict)
    # who the server was busy with while we were queued
    busy_with: dict[Key, int] = field(default_factory=dict)
    server_states: dict[str, int] = field(default_factory=dict)


@dataclass
class _Cycle:
    members: tuple[Key, ...]
    start: int
    lines: list[int]
    edges: list[str]
    end: int | None = None


@dataclass
class _PulseChan:
    attempts: int = 0
    ok: int = 0
    failed: dict[int, int] = field(default_factory=dict)
    received: int = 0
    peak_demand: int = 0  # attempts - received
    peak_queued: int = 0  # ok - received
    demand_now: int = 0
    lines: list[int] = field(default_factory=list)
    first: int | None = None
    last: int | None = None
    senders: set[Key] = field(default_factory=set)


@dataclass
class IpcModel:
    waits: list[_Wait]
    cycles: list[_Cycle]
    pulses: dict[tuple[int, int], _PulseChan]
    channels: dict[tuple[int, int], int]
    receivers: dict[tuple[int, int], set[Key]]
    prio: dict[Key, int]
    last_cycles: int


def build_model(trace: Trace) -> IpcModel:
    threads: dict[Key, _Thread] = {}
    running: dict[int, tuple[Key, int]] = {}
    coid_map: dict[tuple[int, int], tuple[int, int]] = {}
    channels: dict[tuple[int, int], int] = {}
    receivers: dict[tuple[int, int], set[Key]] = {}
    rcvid_sender: dict[int, Key] = {}
    open_waits: dict[Key, _Wait] = {}
    waits: list[_Wait] = []
    cycles: list[_Cycle] = []
    open_cycles: list[_Cycle] = []
    seen_cycles: set[frozenset[Key]] = set()
    pulses: dict[tuple[int, int], _PulseChan] = {}

    def th(key: Key) -> _Thread:
        t = threads.get(key)
        if t is None:
            t = _Thread(key=key)
            threads[key] = t
        return t

    def current(cpu: int) -> _Thread | None:
        r = running.get(cpu)
        return th(r[0]) if r else None

    def server_set(w: _Wait) -> set[Key]:
        if w.phase == "THREPLY" and w.served_by:
            return {w.served_by}
        if w.target and w.target in receivers:
            return {k for k in receivers[w.target] if k != w.client}
        return set()

    def wait_edges(t: _Thread) -> list[Key]:
        w = t.wait
        if w is None or t.state not in BLOCKED:
            return []
        if t.state == "THREPLY":
            return [w.served_by] if w.served_by else []
        if w.target and w.target in receivers:
            rs = [k for k in receivers[w.target] if k != t.key]
            # a SEND-blocked thread only waits if no receiver is free
            if rs and all(threads[k].state != "THRECEIVE" for k in rs if k in threads):
                return rs
        return []

    def heads(keys: set[Key], depth: int = 0) -> set[Key]:
        """Follow servers that are themselves SEND/REPLY-blocked down to the
        thread that actually has to run (e.g. server -> devc-pty)."""
        out: set[Key] = set()
        for k in keys:
            t = threads.get(k)
            nxt = wait_edges(t) if t is not None and t.state in BLOCKED and t.wait else []
            if nxt and depth < 8:
                out |= heads(set(nxt), depth + 1)
            else:
                out.add(k)
        return out

    def find_cycle(start: Key) -> list[Key] | None:
        path: list[Key] = []
        on_path: set[Key] = set()

        def dfs(k: Key, depth: int) -> list[Key] | None:
            if depth > 16:
                return None
            t = threads.get(k)
            if t is None or t.state not in BLOCKED:
                return None
            path.append(k)
            on_path.add(k)
            for nxt in wait_edges(t):
                if nxt == start:
                    return list(path)
                if nxt not in on_path:
                    got = dfs(nxt, depth + 1)
                    if got:
                        return got
            path.pop()
            on_path.discard(k)
            return None

        return dfs(start, 0)

    def close_wait(t: _Thread, cycles_now: int, line: int) -> None:
        w = t.wait
        if w is None:
            return
        span = cycles_now - w.phase_since
        if w.phase == "THSEND":
            w.send_cycles += span
        else:
            w.reply_cycles += span
        w.end = cycles_now
        w.lines.append(line)
        waits.append(w)
        open_waits.pop(t.key, None)
        t.wait = None

    def close_cycles(member: Key, cycles_now: int, line: int) -> None:
        for c in list(open_cycles):
            if member in c.members:
                c.end = cycles_now
                c.lines.append(line)
                open_cycles.remove(c)

    def account_slice(runner: Key, since: int, until: int) -> None:
        if until <= since or not open_waits:
            return
        rp = threads[runner].prio if runner in threads else None
        if rp is None or rp >= KERNEL_HELPER_PRIO:
            return
        for w in open_waits.values():
            servers = server_set(w)
            if runner == w.client:
                continue
            hs = heads(servers)
            if runner in servers or runner in hs:
                continue
            if rp >= w.client_prio:
                continue
            for s in hs:
                st = threads.get(s)
                if st is None or st.prio is None:
                    continue
                if st.state in ("THREADY", "THRUNNING") and st.prio < rp:
                    w.starve_cycles += until - since
                    w.starvers[runner] = w.starvers.get(runner, 0) + (until - since)
                    w.starved_heads[s] = w.starved_heads.get(s, 0) + (until - since)
                    break

    def sample_servers(w: _Wait, span: int) -> None:
        for s in server_set(w):
            st = threads.get(s)
            if st is None:
                continue
            if st.prio is not None:
                w.server_prios.setdefault(s, set()).add(st.prio)
            w.server_states[st.state] = w.server_states.get(st.state, 0) + span

    last_cycles = trace.events[0].cycles if trace.events else 0
    last_sample = last_cycles
    for ev in trace.events:
        last_cycles = ev.cycles
        cls, name = ev.class_name, _call_name(ev)
        if open_waits and ev.cycles > last_sample:
            for w in open_waits.values():
                sample_servers(w, ev.cycles - last_sample)
        last_sample = ev.cycles

        if cls == "THREAD":
            key = ev.thread_key
            if key is None:
                continue
            t = th(key)
            if ev.priority is not None:
                t.prio = ev.priority
            state = ev.event_name
            if state in ("THCREATE",):
                continue
            prev = t.state
            t.state = state
            if state == "THRUNNING":
                r = running.get(ev.cpu)
                if r and r[0] != key:
                    account_slice(r[0], r[1], ev.cycles)
                running[ev.cpu] = (key, ev.cycles)
            if state in BLOCKED:
                if t.wait is None:
                    w = _Wait(
                        client=key,
                        client_prio=t.prio or 0,
                        start=ev.cycles,
                        target=t.target,
                        server_pid=t.server_pid,
                        phase=state,
                        phase_since=ev.cycles,
                        served_by=t.served_by,
                    )
                    w.lines.append(ev.line_no)
                    t.wait = w
                    open_waits[key] = w
                    if state == "THSEND":
                        for s in server_set(w):
                            sv = threads.get(s)
                            if sv is not None and sv.serving and sv.serving != key:
                                w.busy_with[sv.serving] = w.busy_with.get(sv.serving, 0) + 1
                elif prev != state:
                    w = t.wait
                    span = ev.cycles - w.phase_since
                    if w.phase == "THSEND":
                        w.send_cycles += span
                    else:
                        w.reply_cycles += span
                    w.phase = state
                    w.phase_since = ev.cycles
                    w.lines.append(ev.line_no)
                cyc = find_cycle(key)
                if cyc:
                    fs = frozenset(cyc)
                    if fs not in seen_cycles:
                        seen_cycles.add(fs)
                        edges = []
                        for k in cyc:
                            tk = threads[k]
                            edges.append(
                                f"pid {k[0]} tid {k[1]} {tk.state[2:]}-blocked"
                                + (f" on chid {tk.wait.target[1]}" if tk.wait and tk.wait.target else "")
                            )
                        lines = sorted({ln for k in cyc for ln in (threads[k].wait.lines if threads[k].wait else [])})
                        c = _Cycle(members=tuple(cyc), start=ev.cycles, lines=lines, edges=edges)
                        cycles.append(c)
                        open_cycles.append(c)
            else:
                if t.wait is not None and state not in BLOCKED:
                    close_wait(t, ev.cycles, ev.line_no)
                if prev in BLOCKED or state in ("THDEAD", "THDESTROY"):
                    close_cycles(key, ev.cycles, ev.line_no)
            continue

        cur = current(ev.cpu)
        if cur is None:
            continue
        if cls == "KER_CALL":
            cur.pending_call = (name, ev.params)
            if name in SEND_CALLS:
                coid = _as_int(ev.params.get("coid"))
                cur.send_coid = coid
                cur.target = coid_map.get((cur.key[0], coid)) if coid is not None else None
                cur.server_pid = cur.target[0] if cur.target else None
                cur.served_by = None
            elif name in RECV_CALLS:
                chid = _as_int(ev.params.get("chid"))
                if chid is not None:
                    cur.recv_chid = chid
                    receivers.setdefault((cur.key[0], chid), set()).add(cur.key)
            elif name == "MSG_SEND_PULSE":
                coid = _as_int(ev.params.get("coid"))
                tgt = coid_map.get((cur.key[0], coid)) if coid is not None else None
                if tgt is not None:
                    pc = pulses.setdefault(tgt, _PulseChan())
                    pc.attempts += 1
                    pc.senders.add(cur.key)
                    pc.first = pc.first if pc.first is not None else ev.cycles
                    pc.last = ev.cycles
                    pc.demand_now += 1
                    pc.peak_demand = max(pc.peak_demand, pc.demand_now)
                    cur.pending_call = (name, {"_target": tgt, "_line": ev.line_no})
            continue
        if cls == "KER_EXIT":
            pend = cur.pending_call
            if pend and pend[0] == name:
                if name == "CONNECT_ATTACH":
                    coid = _as_int(ev.params.get("coid"))
                    pid = _as_int(pend[1].get("pid"))
                    chid = _as_int(pend[1].get("chid"))
                    if coid is not None and chid is not None:
                        coid_map[(cur.key[0], coid)] = (pid if pid else cur.key[0], chid)
                elif name == "CHANNEL_CREATE":
                    chid = _as_int(ev.params.get("chid"))
                    flags = _as_int(pend[1].get("flags"))
                    if chid is not None:
                        channels[(cur.key[0], chid)] = flags or 0
                elif name == "MSG_SEND_PULSE" and "_target" in pend[1]:
                    pc = pulses[pend[1]["_target"]]
                    rv = _as_int(ev.params.get("ret_val"))
                    if rv is not None and rv < 0:
                        err = _as_int(ev.params.get("errno")) or 0
                        pc.failed[err] = pc.failed.get(err, 0) + 1
                        if len(pc.lines) < 12:
                            pc.lines.append(ev.line_no)
                    else:
                        pc.ok += 1
                        pc.peak_queued = max(pc.peak_queued, pc.ok - pc.received)
                elif name == "MSG_RECEIVEV":
                    spid = _as_int(ev.params.get("pid"))
                    stid = _as_int(ev.params.get("tid"))
                    if spid and stid and (spid, stid) in threads:
                        cur.serving = (spid, stid)
                        s = threads[(spid, stid)]
                        s.served_by = cur.key
                        if s.wait:
                            s.wait.served_by = cur.key
            cur.pending_call = None
            continue
        if cls == "COMM":
            rcvid = _as_int(ev.params.get("rcvid"))
            if ev.event_name == "SND_MESSAGE" and rcvid is not None:
                rcvid_sender[rcvid] = cur.key
                cur.server_pid = _as_int(ev.params.get("pid"))
            elif ev.event_name == "REC_MESSAGE" and rcvid is not None:
                sender = rcvid_sender.get(rcvid)
                cur.serving = sender
                if sender and sender in threads:
                    s = threads[sender]
                    s.served_by = cur.key
                    if s.wait:
                        s.wait.served_by = cur.key
                # every queued waiter on this channel sees who the server is busy with
                for w in open_waits.values():
                    if w.phase == "THSEND" and sender and w.client != sender:
                        if w.target and cur.recv_chid is not None and w.target == (cur.key[0], cur.recv_chid):
                            w.busy_with[sender] = w.busy_with.get(sender, 0) + 1
            elif ev.event_name == "REC_PULSE" and cur.recv_chid is not None:
                tgt = (cur.key[0], cur.recv_chid)
                if tgt in pulses:
                    pc = pulses[tgt]
                    pc.received += 1
                    pc.demand_now = max(0, pc.demand_now - 1)
                    if pc.ok - pc.received <= 0:
                        pc.demand_now = 0  # queue drained: a new burst starts from zero
            continue

    # still-open waits / cycles run to the end of the capture
    for w in list(open_waits.values()):
        span = last_cycles - w.phase_since
        if w.phase == "THSEND":
            w.send_cycles += span
        else:
            w.reply_cycles += span
        w.end = last_cycles
        waits.append(w)
    for c in open_cycles:
        c.end = last_cycles
    prio = {k: t.prio for k, t in threads.items() if t.prio is not None}
    return IpcModel(waits, cycles, pulses, channels, receivers, prio, last_cycles)


def _ms(trace: Trace, cyc: int) -> float:
    cps = trace.cycles_per_sec or 1
    return cyc * 1e3 / cps


def detect_ipc(
    trace: Trace,
    *,
    pids: set[int] | None = None,
    send_blocked_ns: float = 20e6,
    starve_ns: float = 1e6,
    model: IpcModel | None = None,
) -> list[Finding]:
    """Run the IPC detectors. *pids* scopes client-side findings (qtc run passes
    the demo's pids); deadlock cycles are always reported."""
    m = model or build_model(trace)
    cps = trace.cycles_per_sec or 1
    out: list[Finding] = []

    def in_scope(k: Key) -> bool:
        return pids is None or k[0] in pids

    # 1. deadlock cycles
    for c in m.cycles:
        members = ", ".join(f"pid {k[0]} tid {k[1]}" for k in c.members)
        victims = sorted(
            {
                w.client
                for w in m.waits
                if w.client not in c.members
                and (w.served_by in c.members)
                and w.start <= (c.end or m.last_cycles)
                and (w.end or m.last_cycles) >= c.start
            }
        )
        vtxt = ", ".join(f"pid {k[0]} tid {k[1]}" for k in victims) or "none seen"
        end_note = "until the end of the capture" if c.end == m.last_cycles else "until a member was unblocked or destroyed"
        out.append(
            Finding(
                kind="ipc_deadlock",
                severity="critical",
                summary=(
                    f"IPC deadlock: {len(c.members)}-thread SEND/REPLY cycle ({members}) "
                    f"held {_ms(trace, (c.end or m.last_cycles) - c.start):.3f} ms {end_note}"
                ),
                detail="cycle: " + " -> ".join(c.edges) + " -> (back to start); clients stuck behind it: " + vtxt,
                start_cycles=c.start,
                end_cycles=c.end or m.last_cycles,
                evidence=tuple(c.lines[:12]),
                recommendation=(
                    "Enforce a send hierarchy: servers may only MsgSend() 'down' to "
                    "lower-level servers. Notify upward with a non-blocking pulse "
                    "(MsgSendPulse()/MsgDeliverEvent()) or move the call out of the "
                    "receive loop."
                ),
            )
        )
    in_cycle = {k for c in m.cycles for k in c.members}

    # 2. priority inversion through messages
    inverted: set[int] = set()
    for w in m.waits:
        if not in_scope(w.client) or w.client in in_cycle:
            continue
        if w.starve_cycles < starve_ns * cps / 1e9:
            continue
        inverted.add(id(w))
        top = max(w.starvers.items(), key=lambda kv: kv[1])
        srv = w.served_by or next(iter(w.server_prios), None)
        sprios = sorted(w.server_prios.get(srv, set())) if srv else []
        flags = m.channels.get(w.target) if w.target else None
        fixed = flags is not None and flags & CHF_FIXED_PRIORITY
        out.append(
            Finding(
                kind="ipc_priority_inversion",
                severity="high",
                summary=(
                    f"IPC priority inversion: pid {w.client[0]} tid {w.client[1]} (prio {w.client_prio}) "
                    f"blocked {_ms(trace, (w.end or 0) - w.start):.3f} ms in MsgSend "
                    f"(SEND {_ms(trace, w.send_cycles):.3f} ms + REPLY {_ms(trace, w.reply_cycles):.3f} ms); "
                    f"server ran at prio {sprios or '?'} while pid {top[0][0]} tid {top[0][1]} "
                    f"(prio {m.prio.get(top[0], '?')}) ran {_ms(trace, w.starve_cycles):.3f} ms"
                ),
                detail=(
                    f"server={srv} channel={w.target} flags={chf_names(flags)}; "
                    f"starved threads on the server path (runnable below the client): "
                    f"{{{', '.join(f'pid {k[0]} tid {k[1]} prio {m.prio.get(k, chr(63))}: {_ms(trace, v):.3f} ms' for k, v in sorted(w.starved_heads.items(), key=lambda kv: -kv[1]))}}}; "
                    f"lower-than-client runners while the server path was runnable: "
                    f"{{{', '.join(f'pid {k[0]} tid {k[1]} prio {m.prio.get(k, chr(63))}: {_ms(trace, v):.3f} ms' for k, v in sorted(w.starvers.items(), key=lambda kv: -kv[1])[:5])}}} "
                    f"(prio-254 kernel helper time is not counted)"
                ),
                start_cycles=w.start,
                end_cycles=w.end or m.last_cycles,
                evidence=tuple(w.lines[:12]),
                recommendation=(
                    "Remove _NTO_CHF_FIXED_PRIORITY from ChannelCreate() so the server "
                    "inherits the sender's priority (QNX default); QNX 8 also boosts a busy "
                    "server when a higher-priority client SEND-blocks on it."
                    if fixed
                    else "Let the server inherit client priority (no _NTO_CHF_FIXED_PRIORITY) and "
                    "don't hand the request to a fixed-priority worker thread."
                ),
            )
        )

    # 3. head-of-line blocking on a busy server (slow resource manager)
    groups: dict[tuple[Key, tuple[int, int] | None], list[_Wait]] = {}
    for w in m.waits:
        if not in_scope(w.client) or w.client in in_cycle:
            continue
        if id(w) in inverted:
            continue  # already explained as an IPC priority inversion
        if w.send_cycles >= send_blocked_ns * cps / 1e9:
            groups.setdefault((w.client, w.target), []).append(w)
    for (client, target), ws in groups.items():
        worst = max(ws, key=lambda w: (w.end or 0) - w.start)
        busy: dict[Key, int] = {}
        states: dict[str, int] = {}
        for w in ws:
            for k, v in w.busy_with.items():
                busy[k] = busy.get(k, 0) + v
            for s, v in w.server_states.items():
                states[s] = states.get(s, 0) + v
        busy_txt = ", ".join(
            f"pid {k[0]} tid {k[1]} (prio {m.prio.get(k, '?')}) x{v}" for k, v in sorted(busy.items())
        ) or "unknown"
        nrecv = len(m.receivers.get(target, set())) if target else 0
        mutex_ms = _ms(trace, states.get("THMUTEX", 0))
        out.append(
            Finding(
                kind="ipc_send_blocked",
                severity="high",
                summary=(
                    f"Slow server: pid {client[0]} tid {client[1]} (prio {worst.client_prio}) was "
                    f"SEND-queued on pid {target[0] if target else '?'} chid {target[1] if target else '?'} "
                    f"in {len(ws)} request(s); worst wait {_ms(trace, (worst.end or 0) - worst.start):.3f} ms "
                    f"(queued {_ms(trace, worst.send_cycles):.3f} ms, served {_ms(trace, worst.reply_cycles):.3f} ms)"
                ),
                detail=(
                    f"server receive threads on that channel: {nrecv}; server was busy with: {busy_txt}; "
                    f"server time blocked on a mutex while clients waited: {mutex_ms:.3f} ms"
                ),
                start_cycles=worst.start,
                end_cycles=worst.end or m.last_cycles,
                evidence=tuple(worst.lines[:12]),
                recommendation=(
                    "Don't serialize a resource manager behind slow requests: add receive threads "
                    "(thread_pool_*() or several dispatch_block() loops) and release the iofunc "
                    "attribute lock (iofunc_attr_unlock()) around slow device work, or reply first "
                    "and finish the work asynchronously."
                ),
            )
        )

    # 4. dropped pulses
    for tgt, pc in m.pulses.items():
        failed = sum(pc.failed.values())
        if failed == 0:
            continue
        if pids is not None and tgt[0] not in pids and not any(s[0] in pids for s in pc.senders):
            continue
        flags = m.channels.get(tgt)
        errs = ", ".join(f"errno {e}{' (EAGAIN)' if e == 11 else ''} x{n}" for e, n in sorted(pc.failed.items()))
        out.append(
            Finding(
                kind="pulse_dropped",
                severity="high",
                summary=(
                    f"{failed} of {pc.attempts} pulses to pid {tgt[0]} chid {tgt[1]} were refused by the "
                    f"kernel ({errs}); receiver got {pc.received}. Peak backlog demanded "
                    f"{pc.peak_demand}, at most {pc.peak_queued} were ever queued"
                ),
                detail=f"channel flags={chf_names(flags)}; senders={sorted(pc.senders)}; peak_demand={pc.peak_demand}",
                start_cycles=pc.first or 0,
                end_cycles=pc.last or 0,
                evidence=tuple(pc.lines),
                recommendation=(
                    f"The channel's private pulse pool is too small for the burst. Size "
                    f"nto_channel_config.num_pulses above the measured peak backlog "
                    f"({pc.peak_demand}), drain faster (receiver priority), and never ignore "
                    f"MsgSendPulse() errors."
                    if flags is not None and flags & CHF_PULSE_POOL
                    else "Pulse delivery failed; check MsgSendPulse() return values and the "
                    "receiver's backlog."
                ),
            )
        )
    return out


def ipc_stats(trace: Trace, pids: set[int] | None, model: IpcModel | None = None) -> dict:
    """Headline numbers for before/after reports, measured from the trace."""
    m = model or build_model(trace)
    client_waits = [w for w in m.waits if pids is None or w.client[0] in pids]
    # only waits on the demo's own servers (stderr writes to devc-pty are noise)
    own = [w for w in client_waits if w.target and (pids is None or w.target[0] in pids)]
    stats: dict = {"waits": len(own)}
    if own:
        top_prio = max(w.client_prio for w in own)
        tops = [w for w in own if w.client_prio == top_prio]
        worst = max(tops, key=lambda w: (w.end or 0) - w.start)
        stats.update(
            top_prio=top_prio,
            top_client=worst.client,
            top_waits=len(tops),
            top_worst_ms=_ms(trace, (worst.end or 0) - worst.start),
            top_worst_send_ms=_ms(trace, worst.send_cycles),
            top_worst_reply_ms=_ms(trace, worst.reply_cycles),
            top_mean_ms=sum(_ms(trace, (w.end or 0) - w.start) for w in tops) / len(tops),
        )
    stats["cycles"] = len(m.cycles)
    pulse = {}
    for tgt, pc in m.pulses.items():
        if pids is None or tgt[0] in pids:
            pulse[tgt] = {
                "attempts": pc.attempts,
                "ok": pc.ok,
                "failed": sum(pc.failed.values()),
                "received": pc.received,
                "peak_demand": pc.peak_demand,
                "peak_queued": pc.peak_queued,
            }
    stats["pulses"] = pulse
    return stats
