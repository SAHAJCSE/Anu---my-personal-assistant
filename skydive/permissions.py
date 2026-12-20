"""Permission layer: the single place that decides what SKYDIVE may touch.

Three outcomes for any action: allowed automatically (read-only/safe),
needs the user's explicit OK (Gate.confirm), or blocked outright.
There is deliberately NO delete tool and destructive shell commands are blocked.
"""
from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import Callable, Iterable

SENSITIVE_NAMES = {
    ".env", "id_rsa", "id_ed25519", ".npmrc", ".pypirc", ".netrc",
    "credentials", "credentials.json", "known_hosts", "authorized_keys",
}
SENSITIVE_PARTS = {".ssh", ".aws", ".gnupg", ".kube", ".config/gcloud"}
SENSITIVE_HINTS = ("password", "passwd", "secret", "wallet", "seed_phrase", "private_key", "otp")


def check_path(path: str | Path, allowed_dirs: Iterable[Path]) -> tuple[Path | None, str]:
    """Return (resolved_path, "") if access is OK, else (None, reason)."""
    try:
        p = Path(path).expanduser().resolve()
    except Exception as e:  # pragma: no cover
        return None, f"bad path: {e}"
    if not any(p == d or d in p.parents for d in allowed_dirs):
        return None, f"{p} is outside the allowed folders (set SKYDIVE_ALLOWED_DIRS)"
    low_parts = {part.lower() for part in p.parts}
    if p.name.lower() in SENSITIVE_NAMES or low_parts & SENSITIVE_PARTS:
        return None, "sensitive file/folder - blocked"
    if any(h in p.name.lower() for h in SENSITIVE_HINTS):
        return None, "file name looks sensitive - blocked"
    return p, ""


# ---------------------------------------------------------------- shell
DESTRUCTIVE_BINARIES = {
    "rm", "rmdir", "del", "erase", "rd", "format", "mkfs", "dd", "shred", "wipe",
    "shutdown", "reboot", "halt", "poweroff", "diskpart", "fdisk", "sudo", "su",
    "chown", "kill", "killall", "taskkill", "reg", "regedit", "runas",
}
DESTRUCTIVE_PATTERNS = [
    re.compile(r"\bgit\s+reset\s+--hard\b"),
    re.compile(r"\bgit\s+clean\b"),
    re.compile(r"\bgit\s+push\b.*(--force|\s-f\b)"),
    re.compile(r"\bgit\s+branch\s+-D\b"),
    re.compile(r"\bchmod\s+-R\b"),
    re.compile(r"\bnpm\s+(unpublish|publish)\b"),
    re.compile(r"\bdrop\s+(table|database)\b", re.I),
]
SHELL_OPERATORS = re.compile(r"[|;&><`]|\$\(")
SAFE_PREFIXES = [
    ("git", "status"), ("git", "log"), ("git", "branch"), ("git", "remote"),
    ("ls",), ("dir",), ("pwd",), ("whoami",), ("date",), ("echo",),
    ("python", "--version"), ("python3", "--version"),
    ("node", "--version"), ("node", "-v"), ("npm", "--version"), ("npm", "-v"),
    ("java", "-version"), ("java", "--version"), ("javac", "-version"),
    ("pip", "list"), ("npm", "ls"), ("npm", "list"),
]


def classify_command(command: str) -> tuple[str, str]:
    """Return ("blocked"|"safe"|"confirm", reason)."""
    command = command.strip()
    if not command:
        return "blocked", "empty command"
    if SHELL_OPERATORS.search(command):
        return "blocked", "shell operators (| ; & > < ` $()) are not supported - run one plain command at a time"
    try:
        tokens = shlex.split(command, posix=True)
    except ValueError as e:
        return "blocked", f"cannot parse command: {e}"
    if not tokens:
        return "blocked", "empty command"
    if tokens[0].lower().removesuffix(".exe") in DESTRUCTIVE_BINARIES:
        return "blocked", f"'{tokens[0]}' is a destructive command - SKYDIVE will not run it"
    for pat in DESTRUCTIVE_PATTERNS:
        if pat.search(command):
            return "blocked", "destructive operation - SKYDIVE will not run it"
    low = [t.lower() for t in tokens]
    for prefix in SAFE_PREFIXES:
        if tuple(low[: len(prefix)]) == prefix:
            return "safe", ""
    return "confirm", ""


# ---------------------------------------------------------------- confirmation gate
def cli_ask(description: str, allow_always: bool) -> str:
    opts = "[y]es / [n]o / [a]lways this session" if allow_always else "[y]es / [n]o"
    try:
        return input(f"\n  ⚠  SKYDIVE wants to: {description}\n     Allow? {opts}: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return "n"


class Gate:
    """Asks the human before anything with side effects unless auto_approve is enabled."""

    def __init__(self, ask: Callable[[str, bool], str] | None = None, auto_approve: bool = False):
        self._ask = ask or cli_ask
        self.auto_approve = auto_approve
        self.trusted: set[str] = set()

    def confirm(self, key: str, description: str, allow_always: bool = True) -> bool:
        if self.auto_approve or key in self.trusted:
            return True
        answer = self._ask(description, allow_always)
        if answer in ("a", "always") and allow_always:
            self.trusted.add(key)
            return True
        return answer in ("y", "yes", "a", "always") if allow_always else answer in ("y", "yes")
