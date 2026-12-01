"""Optional local/free-model explanations. Never calls a paid API.

Looks for a local `ollama` binary. If it is missing or fails, returns None
and the report stays rule-based. This must not block `qtc run`.
"""

from __future__ import annotations

import shutil
import subprocess

from .model import Finding, Trace


def maybe_explain(trace: Trace, findings: list[Finding], timeout_s: float = 8.0) -> str | None:
    if not findings:
        return None
    ollama = shutil.which("ollama")
    if not ollama:
        return None
    # Do not pull models. Only use whatever is already present.
    try:
        listed = subprocess.run(
            [ollama, "list"],
            text=True,
            capture_output=True,
            timeout=4,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if listed.returncode != 0 or not listed.stdout.strip() or "NAME" in listed.stdout and len(listed.stdout.splitlines()) < 2:
        # header-only or empty
        models = [ln.split()[0] for ln in listed.stdout.splitlines()[1:] if ln.strip()]
        if not models:
            return None
    models = [ln.split()[0] for ln in listed.stdout.splitlines()[1:] if ln.strip()]
    if not models:
        return None
    model = models[0]
    bullets = "\n".join(f"- {f.kind}: {f.summary}" for f in findings[:8])
    prompt = (
        "You are helping a QNX 8.0 kernel-trace report. In 120 words or less, "
        "explain these rule-based findings to a firmware engineer. Do not invent "
        "timings that are not in the bullets.\n"
        f"{bullets}\n"
    )
    try:
        r = subprocess.run(
            [ollama, "run", model],
            input=prompt,
            text=True,
            capture_output=True,
            timeout=timeout_s,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = (r.stdout or "").strip()
    return text or None
