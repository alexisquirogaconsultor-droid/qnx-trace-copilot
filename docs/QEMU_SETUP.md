# Running QNX 8.0 in QEMU on this Linux host

This cannot be finished until a myQNX account exists, the QNX Everywhere
non-commercial license is accepted and deployed, and QNX Software Center
has installed SDP 8.0. What is already true on the development box is
recorded here so the next step is only the licensed download.

## Official path (public docs)

1. Free non-commercial license: https://www.qnx.com/getqnx
   (QNX Everywhere; individual, non-commercial use only).
2. Install [QNX Software Center](https://developers.qnx.com/download/group.html?programid=29178)
   for Linux (the 11 Feb 2025 listing of QSC 2.0.4 is 99.85 MB; confirm the
   current build after login).
3. In QSC, install **QNX SDP 8.0** (typical path `~/qnx800`).
4. Optional prebuilt desktop image: package `com.qnx.qnx800.quickstart.qemu`
   (QSTI), unpack with `unpack_qemu_image.sh`.
5. Load the toolchain and build or run a QEMU image:

```sh
source ~/qnx800/qnxsdp-env.sh
mkdir -p ~/qnx-target && cd ~/qnx-target
mkqnximage --type=qemu --arch=x86_64
mkqnximage --run
```

`mkqnximage` is documented in the SDP 8.0 Utilities Reference. Exit the
guest with `Ctrl+A X` or `mkqnximage --stop`. Official QSTI launch uses
**8 vCPUs and 4 GB of RAM** by default; on a 15 GiB host that is tight, so
prefer a smaller `mkqnximage` image for CLI work (confirm `--help` after
the SDP is installed).

Host OS in the SDP 8.0.5 release notes (25 June 2026): Windows 11, Ubuntu
24.04 LTS, Ubuntu 22.04 LTS, or RHEL 9 (x86_64 only; not macOS, not ARM).
**Debian 13 is not listed.** The QSTI guide describes Ubuntu 22.04/24.04
package names for QEMU and libvirt. This box is Debian 13; treat SDP
install and `mkqnximage` networking as “try, and note any Ubuntu-specific
failure.”

Libvirt / bridge packages from the Ubuntu instructions have **not** been
installed yet. They will be needed if `mkqnximage` expects libvirt’s
default network.

Official docs do not publish a host disk or RAM minimum for the SDP. The
Software Center reports space during the install wizard. This box had 43 GB
free on `/` when checked on 1 December 2026.

## Already done on this box (1 December 2026, Europe/Madrid)

- Debian 13, 8× Intel Xeon, 15 GiB RAM, 43 GB free disk.
- CPU flags include `vmx`. The machine itself is a KVM guest;
  `/sys/module/kvm_intel/parameters/nested` is `Y`.
- `/dev/kvm` is `root:pulse-access` (there is no `kvm` group). User `box`
  was added to `pulse-access`. Nested KVM was verified: `KVM_GET_API_VERSION`
  is 12 and `KVM_CREATE_VM` succeeds; `qemu-system-x86_64 -accel kvm`
  starts. Until the next login, use `sg pulse-access` (or a new session)
  so the group is active.
- `qemu-system-x86` 10.0.13 is installed from Debian apt (free). The QSTI
  guide recommends QEMU 10, so a source build of QEMU is not required.

## After login, in order

1. myQNX account (address still outstanding).
2. Request, accept, and **deploy** the Everywhere license.
3. Download and run QSC; install SDP 8.0 (and optionally the QSTI package).
4. `source ~/qnx800/qnxsdp-env.sh` and run `mkqnximage` as above, with a
   modest RAM/CPU config if the help text allows it.
5. Install libvirt/bridge packages only if `mkqnximage` asks for them.
6. Cross-compile `target/` with `make`, copy the binaries into the guest,
   capture traces, run the host analyzer.
