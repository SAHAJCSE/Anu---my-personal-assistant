"""Terminal commands. Safe read-only commands run directly; everything else needs approval;
destructive commands are blocked. No shell=True, no pipes - one plain command at a time."""
from __future__ import annotations

import shlex
import subprocess

from ..permissions import check_path, classify_command
from . import tool

TIMEOUT = 60


@tool("run_command", "Run ONE plain terminal command (no pipes/redirects) inside an allowed folder, e.g. "
      "'git status', 'npm install', 'python main.py'. Read-only commands run directly; others ask the user.",
      {"command": {"type": "string"}, "cwd": {"type": "string", "description": "working directory"}},
      ["command", "cwd"])
def run_command(ctx, command: str, cwd: str) -> str:
    wd, why = check_path(cwd, ctx.settings.allowed_dirs)
    if not wd or not wd.is_dir():
        return f"BLOCKED: {why or 'cwd is not a directory'}"
    level, reason = classify_command(command)
    if level == "blocked":
        return f"BLOCKED: {reason}"
    if level == "confirm" and not ctx.gate.confirm("shell", f"run `{command}` in {wd}", allow_always=False):
        return "DENIED by user"
    try:
        r = subprocess.run(shlex.split(command), cwd=wd, capture_output=True, text=True,
                           timeout=TIMEOUT, shell=False)
    except FileNotFoundError:
        return f"ERROR: command not found: {shlex.split(command)[0]}"
    except subprocess.TimeoutExpired:
        return f"ERROR: timed out after {TIMEOUT}s"
    out = (r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr.strip() else "")
    return f"exit={r.returncode}\n{out.strip()}"
