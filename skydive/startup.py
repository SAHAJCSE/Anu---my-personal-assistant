"""Windows background auto-start, single-instance lock, RAM trim & desktop shortcut helpers."""
from __future__ import annotations

import ctypes
import gc
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_NAME = "SKYDIVE"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_MUTEX_HANDLE = None


def startup_command() -> str:
    pythonw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    exe = pythonw if pythonw.exists() else Path(sys.executable)
    script = ROOT / "main.py"
    return f'"{exe}" "{script}" --topbar'


def acquire_single_instance(name: str = "Local\\AnuDesktopAgentMutex") -> bool:
    """Return True if this is the only running Anu UI instance on Windows."""
    global _MUTEX_HANDLE
    if not sys.platform.startswith("win"):
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, name)
        if not handle:
            return True
        if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False
        _MUTEX_HANDLE = handle
        return True
    except Exception:
        return True


def trim_working_set() -> None:
    """Release unused Python/startup memory pages back to Windows."""
    gc.collect()
    if sys.platform.startswith("win"):
        try:
            k32 = ctypes.windll.kernel32
            k32.SetProcessWorkingSetSize(k32.GetCurrentProcess(), ctypes.c_size_t(-1), ctypes.c_size_t(-1))
        except Exception:
            pass


def is_autostart_enabled() -> bool:
    if not sys.platform.startswith("win"):
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, APP_NAME)
            return True
    except OSError:
        return False


def set_autostart(enabled: bool) -> bool:
    if not sys.platform.startswith("win"):
        return False
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, startup_command())
            return True
        try:
            winreg.DeleteValue(key, APP_NAME)
        except FileNotFoundError:
            pass
        return False


def _ps_quote(val: Path | str) -> str:
    return str(val).replace("'", "''")


def create_desktop_shortcut() -> str:
    """Create Anu.lnk on the real Windows Desktop (handles OneDrive redirection)."""
    if not sys.platform.startswith("win"):
        return ""
    pythonw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    script = ROOT / "main.py"
    ps = (
        "$desk = [Environment]::GetFolderPath('Desktop'); "
        "$ws = New-Object -ComObject WScript.Shell; "
        "$sc = $ws.CreateShortcut((Join-Path $desk 'Anu.lnk')); "
        f"$sc.TargetPath = '{_ps_quote(pythonw)}'; "
        f"$sc.Arguments = '\"{_ps_quote(script)}\" --topbar'; "
        f"$sc.WorkingDirectory = '{_ps_quote(ROOT)}'; "
        "$sc.Description = 'Anu AI Desktop Assistant'; "
        "$sc.Save(); "
        "Join-Path $desk 'Anu.lnk'"
    )
    out = subprocess.check_output(
        ["powershell", "-NoProfile", "-Command", ps],
        text=True, encoding="utf-8", errors="ignore", timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).strip()
    return out
