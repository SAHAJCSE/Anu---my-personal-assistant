"""Desktop control: open URLs, folders/files, and any installed Windows app."""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import webbrowser
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import yaml

from ..permissions import DESTRUCTIVE_BINARIES, SHELL_OPERATORS, check_path
from . import tool

_START_APPS_CACHE: list[dict[str, str]] | None = None
_START_APPS_CACHE_FILE = Path(__file__).resolve().parent.parent.parent / "data" / "start_apps_cache.json"
_COMMON_ALIASES = {
    "vs code": "vscode",
    "visual studio code": "vscode",
    "brave browser": "brave",
    "google chrome": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "file explorer": "files",
    "explorer": "files",
    "settings": "ms-settings:",
    "windows settings": "ms-settings:",
    "paint": "mspaint",
    "word": "winword",
    "excel": "excel",
    "powerpoint": "powerpnt",
    "cmd": "cmd",
    "powershell": "powershell",
    "calc": "calculator",
}


def _os_key() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    return "mac" if sys.platform == "darwin" else "linux"


def load_apps(ctx) -> dict:
    p = ctx.settings.config_dir / "apps.yaml"
    return yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}


def _get_windows_start_apps(force_refresh: bool = False) -> list[dict[str, str]]:
    global _START_APPS_CACHE
    if _START_APPS_CACHE is not None and not force_refresh:
        return _START_APPS_CACHE
    if not sys.platform.startswith("win"):
        return []
    if not force_refresh and _START_APPS_CACHE_FILE.exists():
        try:
            data = json.loads(_START_APPS_CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list) and data:
                _START_APPS_CACHE = data
                return data
        except Exception:
            pass
    apps: list[dict[str, str]] = []
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"],
            text=True, encoding="utf-8", errors="ignore", timeout=35,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).strip()
        if out:
            data = json.loads(out)
            if isinstance(data, dict):
                data = [data]
            apps = [{"name": str(d.get("Name", "")), "id": str(d.get("AppID", ""))} for d in data if d.get("Name") and d.get("AppID")]
    except Exception:
        return []
    if apps:
        _START_APPS_CACHE = apps
        try:
            _START_APPS_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            _START_APPS_CACHE_FILE.write_text(json.dumps(apps), encoding="utf-8")
        except Exception:
            pass
    return apps


def _find_start_menu_shortcut(query: str) -> Path | None:
    if not sys.platform.startswith("win"):
        return None
    needle = query.lower().strip()
    dirs = [
        Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
        Path(os.environ.get("PROGRAMDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
    ]
    exact, partial = None, []
    for base in dirs:
        if not base.exists():
            continue
        for lnk in base.rglob("*.lnk"):
            stem = lnk.stem.lower()
            if stem == needle:
                exact = lnk
                break
            if needle in stem and "uninstall" not in stem:
                partial.append(lnk)
        if exact:
            break
    if exact:
        return exact
    return sorted(partial, key=lambda p: len(p.stem))[0] if partial else None


_BROWSER_PATHS = {
    "brave": [
        r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
        r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
        str(Path(os.environ.get("LOCALAPPDATA", "")) / r"BraveSoftware\Brave-Browser\Application\brave.exe"),
    ],
    "chrome": [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        str(Path(os.environ.get("LOCALAPPDATA", "")) / r"Google\Chrome\Application\chrome.exe"),
    ],
    "msedge": [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ],
}


def find_browser_exe(browser: str = "") -> str | None:
    b = (browser or "brave").strip().lower()
    if b == "edge":
        b = "msedge"
    exe = shutil.which(b)
    if exe:
        return exe
    for p in _BROWSER_PATHS.get(b, []):
        if p and Path(p).exists():
            return p
    return None


def open_url_in_browser(url: str, browser: str = "brave") -> str:
    """Open URL in a new tab of the preferred browser (Brave by default)."""
    if sys.platform.startswith("win"):
        exe = find_browser_exe(browser)
        if exe:
            subprocess.Popen([exe, url])
            return browser or "brave"
    webbrowser.open_new_tab(url)
    return "default browser"


@tool("open_url", "Open an http(s) website in a new tab of the default browser (Brave).",
      {"url": {"type": "string"}}, ["url"])
def open_url(ctx, url: str) -> str:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.netloc:
        return "ERROR: only full http(s) URLs are allowed"
    if not ctx.gate.confirm("open_url", f"open {url} in your browser"):
        return "DENIED by user"
    used = open_url_in_browser(url, getattr(ctx.settings, "default_browser", "brave"))
    return f"Opened {url} in {used}"


@tool("open_path", "Open a file or folder (inside allowed folders) with the default app.",
      {"path": {"type": "string"}}, ["path"])
def open_path(ctx, path: str) -> str:
    p, why = check_path(path, ctx.settings.allowed_dirs)
    if not p:
        return f"BLOCKED: {why}"
    if not p.exists():
        return f"ERROR: {p} does not exist"
    if not ctx.gate.confirm("open_path", f"open {p}"):
        return "DENIED by user"
    if sys.platform.startswith("win"):
        os.startfile(str(p))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p)])
    return f"Opened {p}"


@tool("list_launchable_apps", "List quick app aliases and installed Windows apps SKYDIVE can launch.")
def list_launchable_apps(ctx) -> str:
    names = list(load_apps(ctx).keys())
    if sys.platform.startswith("win"):
        start = [a["name"] for a in _get_windows_start_apps()][:60]
        return "Aliases: " + ", ".join(names) + ("\nInstalled apps (sample): " + ", ".join(start) if start else "")
    return ", ".join(names) or "(none configured - edit config/apps.yaml)"


def _bin_ok(name: str) -> bool:
    base = name.replace("\\", "/").rsplit("/", 1)[-1].lower()
    for ext in (".exe", ".cmd", ".bat", ".com", ".ps1"):
        if base.endswith(ext):
            base = base[: -len(ext)]
            break
    return base not in DESTRUCTIVE_BINARIES


@tool("open_app", "Launch any installed application by name (e.g. Chrome, Brave, Spotify, WhatsApp, Discord, VS Code, Settings, Word, Excel, Calculator).",
      {"name": {"type": "string"}}, ["name"])
def open_app(ctx, name: str) -> str:
    raw = name.strip()
    if not raw or SHELL_OPERATORS.search(raw) or len(raw) > 120:
        return f"ERROR: '{name}' is not in the allow-list"
    low = raw.lower()
    if not _bin_ok(raw):
        return f"ERROR: '{name}' is not in the allow-list (blocked for safety)"

    apps = load_apps(ctx)
    key = _COMMON_ALIASES.get(low, low)
    k = _os_key()

    # 1. Configured alias in config/apps.yaml
    entry = apps.get(key)
    if entry:
        target = str(entry.get(k) or "").strip()
        if target and not SHELL_OPERATORS.search(target) and _bin_ok(target):
            if not ctx.gate.confirm(f"open_app:{key}", f"launch the app '{raw}'"):
                return "DENIED by user"
            if k == "windows":
                exe_t = shutil.which(target) or shutil.which(f"{target}.exe")
                if exe_t:
                    subprocess.Popen([exe_t])
                else:
                    subprocess.Popen(["cmd", "/c", "start", "", target], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            elif k == "mac":
                subprocess.Popen(["open", "-a", target])
            else:
                subprocess.Popen([target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return f"Launched {raw}"

    if k != "windows":
        return f"ERROR: '{name}' is not in the allow-list. Available: {', '.join(apps)}"

    # 2. Windows ms-settings: URI alias
    if key.startswith("ms-settings:"):
        if not ctx.gate.confirm("open_app:settings", "open Windows Settings"):
            return "DENIED by user"
        os.startfile(key)  # type: ignore[attr-defined]
        return "Launched Settings"

    # 3. Direct executable in PATH
    exe = shutil.which(raw) or shutil.which(key) or shutil.which(f"{raw}.exe")
    if exe:
        if not ctx.gate.confirm(f"open_app:{low}", f"launch '{raw}'"):
            return "DENIED by user"
        subprocess.Popen([exe])
        return f"Launched {raw}"

    # 4. Start Menu shortcut (.lnk)
    lnk = _find_start_menu_shortcut(raw)
    if lnk:
        if not ctx.gate.confirm(f"open_app:{low}", f"launch '{lnk.stem}'"):
            return "DENIED by user"
        os.startfile(str(lnk))  # type: ignore[attr-defined]
        return f"Launched {lnk.stem}"

    # 5. Installed UWP / Windows Store / Start apps (Get-StartApps)
    start_apps = _get_windows_start_apps()
    matches = [a for a in start_apps if low == a["name"].lower()] or [
        a for a in start_apps if low in a["name"].lower() and "uninstall" not in a["name"].lower()
    ]
    if matches:
        best = sorted(matches, key=lambda a: len(a["name"]))[0]
        if not ctx.gate.confirm(f"open_app:{low}", f"launch '{best['name']}'"):
            return "DENIED by user"
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{best['id']}"])
        return f"Launched {best['name']}"

    # 6. Safe single-token fallback via Windows `start`
    if re.fullmatch(r"[A-Za-z0-9._-]+", raw):
        if not ctx.gate.confirm(f"open_app:{low}", f"launch '{raw}'"):
            return "DENIED by user"
        subprocess.Popen(["cmd", "/c", "start", "", raw], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return f"Tried launching {raw}"

    return f"ERROR: could not find installed app '{raw}'"


@tool("system_info", "Current date/time, OS, Python version and free disk space. Read-only.")
def system_info(ctx) -> str:
    du = shutil.disk_usage(os.path.expanduser("~"))
    return (f"now={datetime.now().strftime('%A %Y-%m-%d %H:%M')}; os={platform.platform()}; "
            f"python={platform.python_version()}; disk_free={du.free // 2**30} GB of {du.total // 2**30} GB")
