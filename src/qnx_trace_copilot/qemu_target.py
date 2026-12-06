"""Boot and talk to the local QNX 8.0 QEMU target used by `qtc run`.

On this development box, QEMU 10.0.13 with KVM (--enable-kvm, q35 or pc,
several CPU models) SIGSEGVs the vCPU thread before the monitor is up.
The supported path is TCG with `-cpu max,vendor=GenuineIntel`. Times in
traces are still real guest-cycle times; wall-clock boot is slower than KVM.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

DEFAULT_IMAGE = Path.home() / "qnx-target"
DEFAULT_KEY = Path.home() / ".ssh" / "id_ed25519"
DEFAULT_PORT = 2222
DEFAULT_USER = "root"
DEFAULT_HOST = "127.0.0.1"
# Official mkqnximage --run uses --enable-kvm --cpu host, which hangs here.
TCG_CPU = "max,vendor=GenuineIntel"


class TargetError(RuntimeError):
    pass


def sdp_env() -> dict[str, str]:
    env = os.environ.copy()
    script = Path.home() / "qnx800" / "qnxsdp-env.sh"
    if "QNX_HOST" in env and Path(env["QNX_HOST"]).exists():
        return env
    if not script.exists():
        raise TargetError(f"QNX SDP env not found ({script}); source qnxsdp-env.sh first")
    raw = subprocess.check_output(
        ["bash", "-lc", f"set +x; source {script} >/dev/null; env"],
        text=True,
    )
    for line in raw.splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            env[k] = v
    if "QNX_HOST" not in env:
        raise TargetError("qnxsdp-env.sh did not set QNX_HOST")
    return env


def _ssh_opts(key: Path, known_hosts: Path, port: int) -> list[str]:
    return [
        "-i",
        str(key),
        "-p",
        str(port),
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        f"UserKnownHostsFile={known_hosts}",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "ConnectTimeout=8",
        "-o",
        "LogLevel=ERROR",
    ]


class QnxTarget:
    def __init__(
        self,
        image_dir: Path | None = None,
        ssh_key: Path | None = None,
        port: int = DEFAULT_PORT,
        known_hosts: Path | None = None,
    ) -> None:
        self.image_dir = Path(image_dir or os.environ.get("QTC_QNX_IMAGE", DEFAULT_IMAGE))
        self.ssh_key = Path(ssh_key or os.environ.get("QTC_SSH_KEY", DEFAULT_KEY))
        self.port = port
        self.host = DEFAULT_HOST
        self.user = DEFAULT_USER
        self.known_hosts = known_hosts or Path.home() / ".qtc-known-hosts"
        self.known_hosts.parent.mkdir(parents=True, exist_ok=True)
        self.cpu_mode = "tcg"  # documented; kvm is tried only by probe_kvm()

    @property
    def remote(self) -> str:
        return f"{self.user}@{self.host}"

    def _image_path(self, relative: str, *, regular: bool = False) -> Path:
        """Resolve an image-relative path without accepting symlink components."""
        rel = Path(relative)
        if rel.is_absolute() or ".." in rel.parts:
            raise TargetError(f"image path must stay beneath QTC_QNX_IMAGE: {relative}")
        image = Path(self.image_dir)
        if image.is_symlink():
            raise TargetError(f"QNX image root must not be a symlink: {image}")
        try:
            root = image.resolve(strict=True)
        except OSError as exc:
            raise TargetError(f"QNX image root cannot be resolved: {image}") from exc
        if not root.is_dir():
            raise TargetError(f"QNX image root is not a directory: {root}")
        if os.name != "nt":
            st = root.stat()
            if st.st_uid != os.getuid() or st.st_mode & 0o022:
                raise TargetError(f"QNX image root must be private and user-owned: {root}")
        candidate = root
        for component in rel.parts:
            candidate = candidate / component
            if candidate.is_symlink():
                raise TargetError(f"symlinked QNX image path is rejected: {candidate}")
        if regular and not candidate.is_file():
            raise TargetError(f"QNX image artifact is not a regular file: {candidate}")
        return candidate

    def ssh(self, remote_cmd: str, timeout: int = 120) -> subprocess.CompletedProcess[str]:
        cmd = ["ssh", *_ssh_opts(self.ssh_key, self.known_hosts, self.port), self.remote, remote_cmd]
        return subprocess.run(cmd, text=True, capture_output=True, timeout=timeout)

    def scp_to(self, local: Path, remote_path: str) -> None:
        cmd = [
            "scp",
            "-P",
            str(self.port),
            *_ssh_opts(self.ssh_key, self.known_hosts, self.port)[2:],  # drop -i/-p already set? keep -i
        ]
        # scp uses -P and -i; rebuild cleanly
        cmd = [
            "scp",
            "-i",
            str(self.ssh_key),
            "-P",
            str(self.port),
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            f"UserKnownHostsFile={self.known_hosts}",
            "-o",
            "IdentitiesOnly=yes",
            "-o",
            "LogLevel=ERROR",
            str(local),
            f"{self.remote}:{remote_path}",
        ]
        r = subprocess.run(cmd, text=True, capture_output=True)
        if r.returncode != 0:
            raise TargetError(f"scp to guest failed: {r.stderr or r.stdout}")

    def scp_from(self, remote_path: str, local: Path) -> None:
        local.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            "scp",
            "-i",
            str(self.ssh_key),
            "-P",
            str(self.port),
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            f"UserKnownHostsFile={self.known_hosts}",
            "-o",
            "IdentitiesOnly=yes",
            "-o",
            "LogLevel=ERROR",
            f"{self.remote}:{remote_path}",
            str(local),
        ]
        r = subprocess.run(cmd, text=True, capture_output=True)
        if r.returncode != 0:
            raise TargetError(f"scp from guest failed: {r.stderr or r.stdout}")

    def reachable(self) -> bool:
        try:
            r = self.ssh("uname -a", timeout=12)
        except (subprocess.TimeoutExpired, OSError):
            return False
        return r.returncode == 0 and "QNX" in (r.stdout + r.stderr)

    def qemu_running(self) -> bool:
        try:
            output = self._image_path("output")
        except TargetError:
            return False
        pidf = None
        if getattr(self, "runtime_dir", None) is not None:
            pidf = self.runtime_dir / "qemu.pid"
        else:
            for candidate in sorted(output.glob(".qtc-runtime-*/qemu.pid"), reverse=True):
                if not candidate.is_symlink():
                    self.runtime_dir = candidate.parent
                    pidf = candidate
                    break
            if pidf is None:
                # Compatibility with an older instance, still rejecting links.
                legacy = self._image_path("output/qemu.pid")
                pidf = legacy if legacy.exists() else None
        if pidf is None or pidf.is_symlink() or not pidf.exists():
            return False
        try:
            pid = int(pidf.read_text().strip())
        except (OSError, ValueError):
            return False
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    def boot(self, wait_s: int = 90) -> None:
        # Never treat an arbitrary listener on 127.0.0.1:2222 as the guest.
        # A QEMU instance must exist before any SSH reachability check; host-key
        # verification is strict in _ssh_opts and the scp helpers below.
        if not self.qemu_running():
            self._start_qemu_tcg()
        if self.reachable():
            if self.cpu_mode == "tcg":
                self.cpu_mode = f"tcg ({TCG_CPU})"
            return
        deadline = time.time() + wait_s
        last = ""
        while time.time() < deadline:
            if self.reachable():
                self.cpu_mode = f"tcg ({TCG_CPU})"
                return
            time.sleep(2)
            serial = (self.runtime_dir / "qemu.out") if getattr(self, "runtime_dir", None) else self._image_path("output/qemu.out")
            if serial.exists() and not serial.is_symlink():
                last = serial.read_text(errors="replace")[-200:]
        raise TargetError(
            f"QNX guest did not accept SSH on {self.host}:{self.port} within {wait_s}s. "
            f"Serial tail: {last!r}"
        )

    def _start_qemu_tcg(self) -> None:
        image = Path(self.image_dir)
        output = self._image_path("output")
        output.mkdir(exist_ok=True)
        try:
            ifs = self._image_path("output/ifs.bin", regular=True)
            disk = self._image_path("output/disk-qemu.vmdk", regular=True)
        except TargetError as exc:
            raise TargetError(
                f"No safe QEMU image at {image} (need regular output/ifs.bin and output/disk-qemu.vmdk). "
                "Build with mkqnximage --type=qemu --arch=x86_64"
            ) from exc
        # All runtime files live in a private, unpredictable directory.  The
        # QEMU process never receives a pathname in a shared /tmp directory.
        self.runtime_dir = Path(tempfile.mkdtemp(prefix=".qtc-runtime-", dir=output))
        serial = self.runtime_dir / "qemu.out"
        pidf = self.runtime_dir / "qemu.pid"
        mon = self.runtime_dir / "qtc-qemu-mon.sock"
        log = self.runtime_dir / "qtc-qemu-stderr.txt"
        qemu = shutil.which("qemu-system-x86_64")
        if not qemu:
            raise TargetError("qemu-system-x86_64 not found")
        # TCG is the supported path on this host (see module docstring).
        args = [
            qemu,
            "-smp",
            "1",
            "-cpu",
            TCG_CPU,
            "-m",
            "2G",
            "-drive",
            f"file={disk},if=ide,id=drv0",
            "-netdev",
            f"user,id=net0,hostfwd=tcp:{DEFAULT_HOST}:{self.port}-:22",
            "-device",
            "virtio-net-pci,netdev=net0,mac=52:54:00:8b:64:1a",
            "-display",
            "none",
            "-vga",
            "std",
            "-kernel",
            str(ifs),
            "-serial",
            f"file:{serial}",
            "-monitor",
            f"unix:{mon},server,nowait",
            "-pidfile",
            str(pidf),
        ]
        with log.open("x") as err:
            proc = subprocess.Popen(
                args,
                cwd=str(image),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=err,
                start_new_session=True,
            )
        time.sleep(1)
        if proc.poll() is not None:
            raise TargetError(f"QEMU exited immediately: {log.read_text()[:500]}")
        self.cpu_mode = f"tcg ({TCG_CPU})"

    def stop(self) -> None:
        if getattr(self, "runtime_dir", None) is not None:
            pidf = self.runtime_dir / "qemu.pid"
        else:
            pidf = self._image_path("output/qemu.pid")
        if pidf.is_symlink() or not pidf.exists():
            return
        try:
            pid = int(pidf.read_text().strip())
            os.kill(pid, 15)
        except (ValueError, OSError):
            pass

    def build_c(self, source: Path, output: Path, extra_cflags: list[str] | None = None) -> None:
        env = sdp_env()
        try:
            source = source.resolve(strict=True)
        except OSError as exc:
            raise TargetError(f"qcc source cannot be resolved: {source!s}: {exc}") from exc
        if not source.is_file():
            raise TargetError(f"qcc source is not a regular file: {source!s}")
        qcc = Path(env["QNX_HOST"]) / "usr" / "bin" / "qcc"
        if not qcc.exists():
            # fallback to PATH after env
            qcc = Path(shutil.which("qcc", path=env.get("PATH")) or "qcc")
        output.parent.mkdir(parents=True, exist_ok=True)
        output = output.resolve()
        # Both source and output are absolute regular paths.  In particular,
        # a source named ``@demo.c`` or ``-demo.c`` cannot be interpreted as a
        # qcc response file or option anymore.
        cmd = [str(qcc), "-Wall", "-Wextra", "-O2", "-o", str(output), str(source)]
        if extra_cflags:
            cmd[1:1] = extra_cflags
        r = subprocess.run(cmd, text=True, capture_output=True, env=env)
        if r.returncode != 0:
            raise TargetError(f"qcc failed:\n{r.stderr or r.stdout}")

    def traceprinter(self, kev: Path, out_txt: Path) -> None:
        env = sdp_env()
        tool = Path(env["QNX_HOST"]) / "usr" / "bin" / "traceprinter"
        if not tool.exists():
            w = shutil.which("traceprinter", path=env.get("PATH"))
            if not w:
                raise TargetError("traceprinter not found (source qnxsdp-env.sh)")
            tool = Path(w)
        out_txt.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(
            [str(tool), "-f", str(kev), "-o", str(out_txt)],
            text=True,
            capture_output=True,
            env=env,
        )
        if r.returncode != 0 or not out_txt.exists() or out_txt.stat().st_size == 0:
            raise TargetError(f"traceprinter failed: {r.stderr or r.stdout}")

    def capture(self, binary: Path, dest_dir: Path, duration_s: float = 8.0, name: str = "run") -> dict[str, Path]:
        """Upload *binary*, run it under tracelogger -w, copy the .kev back."""
        dest_dir.mkdir(parents=True, exist_ok=True)
        remote_bin = f"/data/home/root/{binary.name}"
        remote_kev = f"/data/home/root/{name}.kev"
        remote_log = f"/data/home/root/{name}.log"
        self.scp_to(binary, remote_bin)
        script = (
            f"rm -f {remote_kev} {remote_log}; "
            f"chmod +x {remote_bin}; "
            f"tracelogger -f {remote_kev} -s {duration_s:g} -w "
            f"> /data/home/root/{name}.tl.log 2>&1 & "
            f"TPID=$!; sleep 1; "
            f"{remote_bin} > {remote_log} 2>&1; "
            f"echo DEMO_EXIT:$? >> {remote_log}; "
            f"wait $TPID; ls -l {remote_kev}"
        )
        # inversion/deadline runs plus tracelogger duration; add slack
        timeout = max(60, int(duration_s) + 40)
        r = self.ssh(script, timeout=timeout)
        if r.returncode != 0:
            raise TargetError(f"guest capture failed: {r.stderr or r.stdout}")
        kev = dest_dir / f"{name}.kev"
        log = dest_dir / f"{name}.log"
        txt = dest_dir / f"{name}.traceprinter.txt"
        self.scp_from(remote_kev, kev)
        self.scp_from(remote_log, log)
        self.traceprinter(kev, txt)
        return {"kev": kev, "log": log, "trace": txt, "ssh": dest_dir / f"{name}.ssh.txt"}
