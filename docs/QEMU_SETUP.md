# QNX 8.0 QEMU target

This project uses a `mkqnximage --type=qemu` disk on the host, then a
**headless TCG** launch so `qtc run` can SSH in, upload a binary, and
capture traces. Official `mkqnximage --run` is the nicer interactive
path; it is not what `qtc` uses, because `--run` wants KVM and a bridge.

## Supported path: TCG

On the development box used for the Phase 2 captures (Debian 13,
`qemu-system-x86_64` 10.0.13 `1:10.0.13+ds-0+deb13u1`, 1 Dec 2026):

- **Boot to SSH**: about **12 s** wall-clock with TCG.
- **`qtc run ./priority_inversion`** (two 8 s `tracelogger` captures, a
  `qcc` rebuild, analysis, HTML/Markdown): **21.6 s** wall-clock, guest
  already up.
- **`qtc run ./missed_deadline`** (two 5 s captures): **14.8 s** wall-clock.

`tracelogger -s` is guest time (TSC). TCG is slower at *instruction
throughput* than KVM, but the 8 s capture window still elapses in about
8 s of host time because the guest clock tracks the host TSC. The
inversion and deadline numbers in the reports are guest-cycle times
(`TRACE_CYCLES_PER_SEC=2394432116` on the Phase 2 traces), not host
wall-clock.

Plain `-cpu qemu64` under TCG entered long mode and then aborted in
`startup-x86` (`jmp $` / “startup aborted”). The CPU string that boots
is:

```text
-cpu max,vendor=GenuineIntel
```

`qtc` launches (equivalent of):

```bash
qemu-system-x86_64 \
  -smp 1 -cpu max,vendor=GenuineIntel -m 2G \
  -drive file=disk-qemu.vmdk,if=ide,id=drv0 \
  -netdev user,id=net0,hostfwd=tcp::2222-:22 \
  -device virtio-net-pci,netdev=net0,mac=52:54:00:8b:64:1a \
  -display none -vga std \
  -kernel output/ifs.bin \
  -serial file:output/qemu.out \
  -monitor unix:/tmp/qtc-qemu-mon.sock,server,nowait \
  -pidfile output/qemu.pid
```

SSH: `root@127.0.0.1:2222` with the key passed to `mkqnximage --ssh-ident`.
`qtc` uses a dedicated known_hosts file (`~/.qtc-known-hosts`).

## Image (one time)

Requires QNX SDP 8.0 (`source ~/qnx800/qnxsdp-env.sh`), `brctl` /
`bridge-utils` if you also want official `--run` / `getip`, and
`iputils-ping`.

```bash
source ~/qnx800/qnxsdp-env.sh
mkdir -p ~/qnx-target && cd ~/qnx-target
mkqnximage --type=qemu --arch=x86_64 --cpu=2 --ram=2G \
  --ssh-ident ~/.ssh/id_ed25519.pub --sshd-pregen=yes
```

`qtc` currently starts the guest with **1** vCPU. That matches the
Phase 1/2 traces (`TRACE_CPU_NUM=1`) and keeps inversion visible on a
uniprocessor.

## KVM was tried again, and still is not usable here

The host has `/dev/kvm` and `nested=Y`. Official `mkqnximage --run` uses
`--enable-kvm --cpu host`. On this box the KVM vCPU thread **SIGSEGVs**
before the QEMU monitor prompt appears (often ~16 ms after clone;
`ARCH_REQ_XCOMP_GUEST_PERM` / XTILE was observed on the host CPU).

Re-probed in Phase 2, all of these failed the same way (no `(qemu)`
prompt):

- `-cpu host`, `qemu64`, `SandyBridge`, `Nehalem`, with and without AMX/XSAVE
- `-machine q35,accel=kvm` with `max` or `qemu64` plus `vendor=GenuineIntel`
- `-machine pc,accel=kvm` with `max` plus `vendor=GenuineIntel`
- `kernel-irqchip=split`

Debian 13 has **no backports package of a newer QEMU** than 10.0.13, so
that escape hatch was not available.

Until a KVM combination stays up, **TCG is the supported path** and is
what `qtc run` uses. Times in the reports remain real guest-cycle times.

## Stopping the guest

```bash
# qtc leaves the guest running so the next command can reuse it
kill "$(cat ~/qnx-target/output/qemu.pid)"
```
