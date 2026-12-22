"""Build lightweight (<15 MB) fast-starting AnuSetup.exe using PyInstaller."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

EXCLUDES = [
    "torch", "torchaudio", "torchvision", "triton", "sympy", "scipy",
    "numpy", "pandas", "matplotlib", "sklearn", "PIL", "Pillow",
    "faster_whisper", "ctranslate2", "av", "onnxruntime", "openwakeword",
    "pygame", "sounddevice", "edge_tts", "yt_dlp", "curl_cffi",
    "google", "pydantic", "yaml", "dotenv", "requests", "urllib3",
    "pyautogui", "mss", "pycaw", "comtypes", "pynput", "win32com",
    "pytest", "unittest", "pydoc", "sqlite3",
]


def main() -> int:
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name", "AnuSetup",
        "--add-data", f"{ROOT / 'main.py'};.",
        "--add-data", f"{ROOT / 'requirements.txt'};.",
        "--add-data", f"{ROOT / 'requirements-voice.txt'};.",
        "--add-data", f"{ROOT / '.env.example'};.",
        "--add-data", f"{ROOT / 'config'};config",
        "--add-data", f"{ROOT / 'skydive'};skydive",
    ]
    for mod in EXCLUDES:
        cmd.extend(["--exclude-module", mod])
    cmd.append(str(ROOT / "setup_bootstrap.py"))
    print("Building lightweight AnuSetup.exe...")
    return subprocess.call(cmd, cwd=str(ROOT))


if __name__ == "__main__":
    raise SystemExit(main())
