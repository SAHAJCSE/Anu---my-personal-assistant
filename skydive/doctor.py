"""`python main.py --doctor`: verifies your setup and your API key actually works."""
from __future__ import annotations

import importlib.util
import sys

from .config import settings


def _line(ok: bool | None, label: str, detail: str = "") -> None:
    mark = {True: "✅", False: "❌", None: "➖"}[ok]
    print(f"{mark} {label}" + (f" - {detail}" if detail else ""))


def run() -> int:
    bad = 0
    _line(sys.version_info >= (3, 10), "Python >= 3.10", sys.version.split()[0])
    bad += sys.version_info < (3, 10)

    try:
        from .memory import redact_secrets
        from .providers import make_provider
        prov = make_provider(settings)
        model = settings.get_model(settings.provider) or prov.model
        _line(True, f"{settings.provider} API ({model})", f"replied: {prov.ping()!r}")
    except Exception as e:
        from .memory import redact_secrets
        _line(False, f"{settings.provider} API", f"{type(e).__name__}: {redact_secrets(str(e))[:200]}")
        bad += 1

    for d in settings.allowed_dirs:
        _line(True if d.exists() else None, f"allowed folder {d}", "" if d.exists() else "does not exist yet (create it or edit SKYDIVE_ALLOWED_DIRS)")
    try:
        import requests
        r = requests.get("https://api.github.com/rate_limit", timeout=8)
        _line(r.ok, "GitHub API reachable", f"{r.json()['resources']['core']['remaining']} requests left"
              if r.ok else str(r.status_code))
    except Exception as e:
        _line(False, "GitHub API", str(e)[:100])

    print("\nOptional voice dependencies:")
    for mod, why in [("faster_whisper", "speech-to-text"), ("sounddevice", "microphone"), ("edge_tts", "text-to-speech"),
                     ("pygame", "interruptible playback"), ("openwakeword", "wake word")]:
        _line(importlib.util.find_spec(mod) is not None, mod, why)
    try:
        import sounddevice as sd
        _line(any(d["max_input_channels"] > 0 for d in sd.query_devices()), "microphone detected")
    except Exception:
        _line(None, "microphone check skipped")
    print("\nAll core checks passed." if not bad else f"\n{bad} core problem(s) found - fix those first.")
    return 1 if bad else 0
