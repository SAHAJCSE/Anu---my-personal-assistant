"""Lightweight (<15 MB) fast-starting Setup & System Requirements Installer for Anu AI."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.request
from pathlib import Path

APP_NAME = "Anu AI"
PYTHON_URL = "https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe"
REQUIRED_MODULES = (
    "google.genai",
    "dotenv",
    "yaml",
    "pyautogui",
    "mss",
    "pycaw",
    "sounddevice",
    "numpy",
    "edge_tts",
    "pygame",
    "faster_whisper",
)

BG = "#f8fafc"
CARD = "#ffffff"
CARD_SOFT = "#f1f5f9"
TEXT = "#0f172a"
SUB = "#475569"
LINE = "#cbd5e1"
ACCENT = "#2563eb"
GREEN = "#16a34a"
RED = "#dc2626"

_RE_PIP_DL = re.compile(r"Downloading\s+\S+\s+\(([\d.]+)\s*(kB|MB|GB|B)\)", re.I)


def _bundle_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


def _resolve_app_dir() -> Path:
    exe_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    if (exe_dir / "main.py").exists() and (exe_dir / "skydive").is_dir():
        return exe_dir
    install_dir = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "AnuAI"
    return install_dir


def _sync_app_files(src: Path, dst: Path) -> None:
    """Copy lightweight app source & config files to dst if missing."""
    dst.mkdir(parents=True, exist_ok=True)
    for rel in ("main.py", "requirements.txt", "requirements-voice.txt", ".env.example"):
        s = src / rel
        d = dst / rel
        if s.exists() and not d.exists():
            shutil.copy2(s, d)
    for folder in ("config", "skydive"):
        s_dir = src / folder
        d_dir = dst / folder
        if s_dir.exists() and not d_dir.exists():
            shutil.copytree(s_dir, d_dir, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def _find_python310_plus() -> str | None:
    for candidate in (
        shutil.which("python"),
        shutil.which("py"),
        str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python" / "Python313" / "python.exe"),
        str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python" / "Python312" / "python.exe"),
        str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python" / "Python311" / "python.exe"),
    ):
        if not candidate or not Path(candidate).exists():
            continue
        args = [candidate, "-3", "-c", "import sys; print(sys.executable); print(sys.version_info[:2] >= (3, 10))"] if Path(candidate).name.lower() == "py.exe" else [candidate, "-c", "import sys; print(sys.executable); print(sys.version_info[:2] >= (3, 10))"]
        try:
            r = subprocess.run(args, capture_output=True, text=True, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
            if r.returncode == 0 and len(lines) >= 2 and lines[1] == "True":
                return lines[0]
        except Exception:
            pass
    return None


def _venv_python(app_dir: Path) -> Path:
    return app_dir / ".venv" / "Scripts" / "python.exe"


def _check_missing_modules(py_exe: Path) -> list[str]:
    if not py_exe.exists():
        return list(REQUIRED_MODULES)
    code = (
        "import importlib.util, json, sys;"
        f"mods={list(REQUIRED_MODULES)!r};"
        "missing=[m for m in mods if importlib.util.find_spec(m) is None];"
        "print(json.dumps(missing))"
    )
    try:
        r = subprocess.run(
            [str(py_exe), "-c", code],
            capture_output=True, text=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if r.returncode == 0:
            import json
            return list(json.loads(r.stdout.strip() or "[]"))
    except Exception:
        pass
    return list(REQUIRED_MODULES)


def _dpi_aware() -> None:
    if sys.platform.startswith("win"):
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                import ctypes
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


class RequirementsBootstrapUI:
    """Fast splash/installer window that checks & auto-installs missing requirements with MB progress."""

    def __init__(self) -> None:
        _dpi_aware()
        self.app_dir = _resolve_app_dir()
        self.bundle = _bundle_root()
        self.ready_py: Path | None = None
        self._closing = False

        self.root = tk.Tk()
        self.root.title("Anu AI — System Check & Installer")
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        w, h = 540, 310
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        card = tk.Frame(self.root, bg=CARD, padx=24, pady=20, highlightbackground=LINE, highlightthickness=1)
        card.pack(fill="both", expand=True, padx=16, pady=16)

        tk.Label(card, text="Anu AI — Preparing Your Assistant", fg=TEXT, bg=CARD, font=("Trebuchet MS", 13, "bold")).pack(anchor="w")
        self.status_lbl = tk.Label(card, text="Checking system requirements...", fg=SUB, bg=CARD, font=("Segoe UI", 9))
        self.status_lbl.pack(anchor="w", pady=(4, 14))

        self.prog_cv = tk.Canvas(card, width=420, height=12, bg=CARD_SOFT, highlightthickness=0)
        self.prog_cv.pack(fill="x", pady=(0, 8))
        self.prog_bar = self.prog_cv.create_rectangle(0, 0, 12, 12, fill=ACCENT, outline="")

        self.mb_lbl = tk.Label(card, text="0.0 MB downloaded", fg=ACCENT, bg=CARD, font=("Segoe UI Semibold", 9))
        self.mb_lbl.pack(anchor="w", pady=(0, 10))

        self.detail_lbl = tk.Label(card, text="", fg=SUB, bg=CARD_SOFT, font=("Consolas", 8),
                                   padx=10, pady=8, anchor="w", justify="left", width=56)
        self.detail_lbl.pack(fill="x")

    def _set_ui(self, status: str, pct: float | None = None, mb_text: str | None = None, detail: str | None = None, color: str = ACCENT) -> None:
        if self._closing:
            return
        def _upd():
            if self._closing:
                return
            self.status_lbl.configure(text=status)
            if pct is not None:
                p = max(0.02, min(1.0, pct))
                self.prog_cv.coords(self.prog_bar, 0, 0, int(420 * p), 12)
                self.prog_cv.itemconfigure(self.prog_bar, fill=color)
            if mb_text is not None:
                self.mb_lbl.configure(text=mb_text, fg=color)
            if detail is not None:
                self.detail_lbl.configure(text=detail[:110])
        self.root.after(0, _upd)

    def _download_file(self, url: str, dest: Path, label: str) -> None:
        req = urllib.request.Request(url, headers={"User-Agent": "AnuAI-Setup/1.0"})
        t0 = time.monotonic()
        with urllib.request.urlopen(req, timeout=30) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            got = 0
            with dest.open("wb") as f:
                while not self._closing:
                    chunk = resp.read(524288)
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
                    got_mb = got / (1024 * 1024)
                    elapsed = max(0.1, time.monotonic() - t0)
                    speed = got_mb / elapsed
                    if total > 0:
                        tot_mb = total / (1024 * 1024)
                        pct = got / total
                        self._set_ui(
                            f"Downloading {label}... ({speed:.1f} MB/s)",
                            pct,
                            f"{got_mb:.1f} MB / {tot_mb:.1f} MB ({int(pct * 100)}%)",
                            str(dest.name),
                        )
                    else:
                        self._set_ui(f"Downloading {label}... ({speed:.1f} MB/s)", 0.35, f"{got_mb:.1f} MB downloaded", str(dest.name))

    def _worker(self) -> None:
        try:
            _sync_app_files(self.bundle, self.app_dir)
            vpy = _venv_python(self.app_dir)

            # Fast path: venv already exists & has all packages -> <0.3s
            missing = _check_missing_modules(vpy)
            if vpy.exists() and not missing:
                self.ready_py = vpy
                self._set_ui("All requirements ready!", 1.0, "Ready (0 MB needed)", "Launching Anu Setup...", GREEN)
                self.root.after(220, self._finish)
                return

            # Step 1: Ensure Python 3.10+
            self._set_ui("Checking Python 3.10+...", 0.12, "Checking...", "")
            sys_py = _find_python310_plus()
            if not sys_py:
                inst = self.app_dir / "python-installer.exe"
                self._download_file(PYTHON_URL, inst, "Python 3.12")
                self._set_ui("Installing Python 3.12 (silent)...", 0.30, "Installing Python...", "Please wait...")
                subprocess.run([str(inst), "/quiet", "InstallAllUsers=0", "PrependPath=1", "Include_test=0"], check=True)
                try:
                    inst.unlink()
                except OSError:
                    pass
                sys_py = _find_python310_plus()
                if not sys_py:
                    raise RuntimeError("Python installation finished, but python.exe was not found.")

            # Step 2: Create .venv if missing
            if not vpy.exists():
                self._set_ui("Creating local virtual environment (.venv)...", 0.38, "Setting up .venv...", str(self.app_dir))
                subprocess.run(
                    [sys_py, "-m", "venv", str(self.app_dir / ".venv")],
                    check=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )

            # Step 3: Fast parallel install via uv (10-20x faster than pip), with pip --prefer-binary fallback
            req_files = [rf for rf in (self.app_dir / "requirements.txt", self.app_dir / "requirements-voice.txt") if rf.exists()]
            uv_exe = vpy.with_name("uv.exe")
            if not uv_exe.exists():
                self._set_ui("Enabling fast parallel downloader...", 0.42, "Preparing fast installer...", "Installing uv")
                subprocess.run(
                    [str(vpy), "-m", "pip", "install", "--prefer-binary", "-q", "uv"],
                    capture_output=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )

            if uv_exe.exists():
                cmd = [str(uv_exe), "pip", "install", "--python", str(vpy)]
            else:
                cmd = [str(vpy), "-m", "pip", "install", "--prefer-binary", "--progress-bar", "off"]
            for rf in req_files:
                cmd.extend(["-r", str(rf)])

            total_dl_mb = 0.0
            pkg_count = 0
            t_start = time.monotonic()
            done_flag = threading.Event()
            self._set_ui("Downloading & installing Anu dependencies...", 0.46, "0.0 MB downloaded", f"Installing {len(missing)} missing packages...")

            def _heartbeat() -> None:
                dots = 0
                while not done_flag.is_set() and not self._closing:
                    dots = (dots + 1) % 4
                    elapsed = int(time.monotonic() - t_start)
                    pct = min(0.95, 0.46 + pkg_count * 0.03 + min(0.25, elapsed * 0.005))
                    self._set_ui(
                        f"Downloading & installing packages{'.' * dots}",
                        pct,
                        f"{total_dl_mb:.1f} MB downloaded  •  {elapsed}s",
                        None,
                    )
                    done_flag.wait(0.5)

            threading.Thread(target=_heartbeat, daemon=True).start()
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            assert proc.stdout is not None
            for line in proc.stdout:
                if self._closing:
                    proc.terminate()
                    done_flag.set()
                    return
                s = line.strip()
                if not s:
                    continue
                m = _RE_PIP_DL.search(s)
                if m:
                    val = float(m.group(1))
                    unit = m.group(2).lower()
                    mb = val / 1024.0 if unit == "kb" else (val * 1024.0 if unit == "gb" else (val / (1024 * 1024) if unit == "b" else val))
                    total_dl_mb += mb
                    pkg_count += 1
                    pct = min(0.95, 0.46 + pkg_count * 0.03)
                    self._set_ui("Downloading & installing packages...", pct, f"{total_dl_mb:.1f} MB downloaded", s)
                elif s.startswith(("Collecting ", "Downloading ", "Prepared ", "Installed ", "Installing collected packages")):
                    pkg_count += 1
                    self._set_ui("Installing packages...", min(0.97, 0.50 + pkg_count * 0.025), None, s)
            rc = proc.wait()
            done_flag.set()
            if rc != 0:
                raise RuntimeError(f"Package installation exited with code {rc}")

            self.ready_py = vpy
            self._set_ui("Setup requirements installed!", 1.0, f"{total_dl_mb:.1f} MB downloaded — Complete", "Launching Anu Setup...", GREEN)
            self.root.after(300, self._finish)
        except Exception as e:
            self._set_ui("Requirement installation failed", 1.0, "Error", str(e), RED)

    def _finish(self) -> None:
        self._closing = True
        try:
            self.root.destroy()
        except Exception:
            pass

    def _on_close(self) -> None:
        self._closing = True
        self.ready_py = None
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self) -> int:
        threading.Thread(target=self._worker, daemon=True).start()
        self.root.mainloop()
        if not self.ready_py or not self.ready_py.exists():
            return 1
        # Launch Anu Setup Wizard or Topbar directly in the fast .venv Python (zero _MEI unpack!)
        pyw = self.ready_py.with_name("pythonw.exe")
        runner = str(pyw if pyw.exists() else self.ready_py)
        env_exists = (self.app_dir / ".env").exists()
        flag = "--topbar" if (env_exists and "--setup" not in sys.argv and "setup" not in Path(sys.executable).stem.lower()) else "--setup"
        if "--topbar" in sys.argv:
            flag = "--topbar"
        subprocess.Popen([runner, str(self.app_dir / "main.py"), flag], cwd=str(self.app_dir))
        return 0


if __name__ == "__main__":
    raise SystemExit(RequirementsBootstrapUI().run())
