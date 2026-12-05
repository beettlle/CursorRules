#!/usr/bin/env python3
"""Headless Cursor `agent` CLI preflight and stream-json execution helpers."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path


def preflight_agent_cli(model: str | None) -> str | None:
    if not shutil.which("agent"):
        return "`agent` CLI not found on PATH; install Cursor CLI or run with --dry-run."
    if not model:
        print(
            "WARNING: --model not set; default Cursor CLI model may stall reconnecting in headless mode. "
            "Pass --model <slug> from `agent --list-models`.",
            file=sys.stderr,
        )
    try:
        proc = subprocess.run(
            ["agent", "status"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except subprocess.TimeoutExpired:
        return "`agent status` timed out (10s); check Cursor CLI login or unsandboxed API access."
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        return f"`agent status` failed (rc={proc.returncode}): {detail}"
    return None


def _kill_process_group(proc: subprocess.Popen[str]) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def run_agent(
    workspace: Path,
    prompt: str,
    mode: str,
    model: str | None,
    timeout_s: int,
    log_path: Path,
    max_reconnects: int = 5,
) -> int:
    cmd = ["agent", "--print", "--output-format", "stream-json", "--trust", "--workspace", str(workspace)]
    cmd.extend(["--mode", "ask"] if mode == "ask" else ["--force"])
    if model:
        cmd.extend(["--model", model])
    cmd.append(prompt)

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    timed_out = threading.Event()
    stalled = False
    reconnects = 0
    saw_output = False
    lines: list[str] = []

    def _on_timeout() -> None:
        timed_out.set()
        _kill_process_group(proc)

    timer = threading.Timer(timeout_s, _on_timeout)
    timer.start()
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.append(line)
            if '"subtype":"reconnecting"' in line or '"subtype": "reconnecting"' in line:
                reconnects += 1
                if not saw_output and reconnects >= max_reconnects:
                    stalled = True
                    _kill_process_group(proc)
                    break
            elif '"type":"assistant"' in line or '"type":"result"' in line:
                saw_output = True
        rc = proc.wait()
    finally:
        timer.cancel()

    if stalled:
        lines.append(
            json.dumps(
                {
                    "type": "error",
                    "error": f"aborted after {reconnects} connection reconnects (check sandbox/network/model)",
                }
            )
            + "\n"
        )
        rc = 125
    elif timed_out.is_set():
        lines.append(json.dumps({"type": "error", "error": f"timeout after {timeout_s}s"}) + "\n")
        rc = 124

    log_path.write_text("".join(lines), encoding="utf-8")
    return rc
