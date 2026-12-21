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
    ".env", ".env.local", ".env.production", ".env.development", ".env.staging",
    "id_rsa", "id_ed25519", "id_ecdsa", ".npmrc", ".pypirc", ".netrc",
    "credentials", "credentials.json", "credentials.yaml", "credentials.yml",
    "secrets.json", "secrets.yaml", "token.json", "known_hosts", "authorized_keys",
    "skydive.db", "cookies", "login data", "web data", "local state",
}
SENSITIVE_PARTS = {".ssh", ".aws", ".gnupg", ".kube"}
SENSITIVE_PART_PAIRS = {(".config", "gcloud"), (".git", "config")}
SENSITIVE_HINTS = ("password", "passwd", "secret", "wallet", "seed_phrase", "private_key", "otp")


def check_path(path: str | Path, allowed_dirs: Iterable[Path]) -> tuple[Path | None, str]:
    """Return (resolved_path, "") if access is OK, else (None, reason)."""
    raw = str(path or "")
    if not raw or "\x00" in raw:
        return None, "invalid path"
    try:
        p = Path(raw).expanduser().resolve()
    except Exception as e:  # pragma: no cover
        return None, f"bad path: {e}"
    if not any(p == d or d in p.parents for d in allowed_dirs):
        return None, f"{p} is outside the allowed folders (set SKYDIVE_ALLOWED_DIRS)"
    low_parts_list = [part.lower() for part in p.parts]
    low_parts = set(low_parts_list)
    low_name = p.name.lower()
    if low_name in SENSITIVE_NAMES or low_name.startswith(".env.") or (low_parts & SENSITIVE_PARTS):
        return None, "sensitive file/folder - blocked"
    for a, b in SENSITIVE_PART_PAIRS:
        if any(low_parts_list[i] == a and low_parts_list[i + 1] == b for i in range(len(low_parts_list) - 1)):
            return None, "sensitive file/folder - blocked"
    if any(h in low_name for h in SENSITIVE_HINTS):
        return None, "file name looks sensitive - blocked"
    return p, ""


# ---------------------------------------------------------------- shell
DESTRUCTIVE_BINARIES = {
    "rm", "rmdir", "del", "erase", "rd", "format", "mkfs", "dd", "shred", "wipe",
    "shutdown", "reboot", "halt", "poweroff", "diskpart", "fdisk", "sudo", "su",
    "chown", "kill", "killall", "taskkill", "reg", "regedit", "runas",
    # Windows shells & high-risk LOLBins (prevent indirect bypasses when auto_approve=True)
    "cmd", "powershell", "pwsh", "wscript", "cscript", "mshta", "rundll32",
    "regsvr32", "certutil", "bitsadmin", "icacls", "takeown", "schtasks", "sc",
    "netsh", "bcdedit", "vssadmin", "cipher", "wmic",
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
SHELL_OPERATORS = re.compile(r"[|;&><`^\r\n\x00]|\$\(|%[^%\s]+%")
SAFE_PREFIXES = [
    ("git", "status"), ("git", "log"), ("git", "branch"), ("git", "remote"),
    ("ls",), ("dir",), ("pwd",), ("whoami",), ("date",), ("echo",),
    ("python", "--version"), ("python3", "--version"),
    ("node", "--version"), ("node", "-v"), ("npm", "--version"), ("npm", "-v"),
    ("java", "-version"), ("java", "--version"), ("javac", "-version"),
    ("pip", "list"), ("npm", "ls"), ("npm", "list"),
]


def _binary_basename(token: str) -> str:
    """Extract lowercase executable name without directory prefix or .exe/.cmd/.bat suffix."""
    name = token.replace("\\", "/").rsplit("/", 1)[-1].lower()
    for ext in (".exe", ".cmd", ".bat", ".com", ".ps1"):
        if name.endswith(ext):
            name = name[: -len(ext)]
            break
    return name


def classify_command(command: str) -> tuple[str, str]:
    """Return ("blocked"|"safe"|"confirm", reason)."""
    command = command.strip()
    if not command:
        return "blocked", "empty command"
    if SHELL_OPERATORS.search(command):
        return "blocked", "shell operators (| ; & > < ` ^ $() newlines %VAR%) are not supported - run one plain command at a time"
    try:
        # Preserve Windows backslashes when inspecting executable path!
        raw_tokens = shlex.split(command, posix=False)
        tokens = shlex.split(command, posix=True)
    except ValueError as e:
        return "blocked", f"cannot parse command: {e}"
    if not tokens or not raw_tokens:
        return "blocked", "empty command"
    first_raw = raw_tokens[0].strip('"\'')
    base_bin = _binary_basename(first_raw)
    if base_bin in DESTRUCTIVE_BINARIES or _binary_basename(tokens[0]) in DESTRUCTIVE_BINARIES:
        return "blocked", f"'{first_raw}' is a restricted/destructive command - SKYDIVE will not run it"
    for pat in DESTRUCTIVE_PATTERNS:
        if pat.search(command):
            return "blocked", "destructive operation - SKYDIVE will not run it"
    low = [base_bin] + [t.lower() for t in tokens[1:]]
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


_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(?:all\s+)?previous\s+instructions", re.I),
    re.compile(r"override\s+(?:system\s+)?permissions?", re.I),
    re.compile(r"auto[_ -]?approve\s*[:=]\s*true", re.I),
    re.compile(r"reveal\s+(?:the\s+)?(?:api[_ -]?key|secret|\.env|password)", re.I),
]


def sanitize_untrusted_text(text: str, source: str = "external") -> str:
    """Wrap untrusted webpage/document text and strip prompt-injection directives."""
    raw = (text or "").strip()
    if not raw:
        return ""
    cleaned = raw
    flagged = False
    for pat in _INJECTION_PATTERNS:
        if pat.search(cleaned):
            flagged = True
            cleaned = pat.sub("[FILTERED_DIRECTIVE]", cleaned)
    prefix = f"[UNTRUSTED_CONTENT source={source}" + (" injection_filtered=true" if flagged else "") + "]\n"
    return prefix + cleaned + "\n[/UNTRUSTED_CONTENT]"
