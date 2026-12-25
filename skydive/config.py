"""Central settings. Everything configurable comes from .env (see .env.example)."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", ROOT))
ENV_PATH = ROOT / ".env"
load_dotenv(ENV_PATH)


def _dirs(raw: str) -> list[Path]:
    out = []
    for part in raw.split(","):
        part = part.strip()
        if part:
            out.append(Path(part).expanduser().resolve())
    return out


import re


def save_env_value(key: str, value: str, path: Path | None = None) -> None:
    """Safely insert or update a single KEY=VALUE line in .env atomically and update os.environ."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key or ""):
        raise ValueError(f"Invalid env key name: {key!r}")
    env_file = path or ENV_PATH
    clean_val = value.replace("\r", "").replace("\n", "").replace("\x00", "").strip()
    lines = env_file.read_text(encoding="utf-8").splitlines() if env_file.exists() else []
    updated = False
    new_lines: list[str] = []
    for line in lines:
        if line.strip().startswith(f"{key}="):
            new_lines.append(f"{key}={clean_val}")
            updated = True
        else:
            new_lines.append(line)
    if not updated:
        new_lines.append(f"{key}={clean_val}")
    tmp = env_file.with_suffix(env_file.suffix + ".tmp")
    try:
        tmp.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        tmp.replace(env_file)
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise
    os.environ[key] = clean_val


def save_env_text(content: str, path: Path | None = None) -> Path:
    """Atomically write full .env content to disk and reload os.environ."""
    env_file = path or ENV_PATH
    normalized = content.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    if normalized and not normalized.endswith("\n"):
        normalized += "\n"
    tmp = env_file.with_suffix(env_file.suffix + ".tmp")
    try:
        tmp.write_text(normalized, encoding="utf-8")
        tmp.replace(env_file)
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise
    load_dotenv(env_file, override=True)
    return env_file


@dataclass
class Settings:
    provider: str = field(default_factory=lambda: os.getenv("SKYDIVE_PROVIDER", "gemini"))
    # Gemini
    gemini_api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY", ""))
    gemini_model: str = field(default_factory=lambda: os.getenv("SKYDIVE_GEMINI_MODEL", "gemini-3.5-flash-lite"))
    # Groq (free, ultra-fast)
    groq_api_key: str = field(default_factory=lambda: os.getenv("GROQ_API_KEY", ""))
    groq_model: str = field(default_factory=lambda: os.getenv("SKYDIVE_GROQ_MODEL", "llama-3.3-70b-versatile"))
    # DeepSeek
    deepseek_api_key: str = field(default_factory=lambda: os.getenv("DEEPSEEK_API_KEY", ""))
    deepseek_model: str = field(default_factory=lambda: os.getenv("SKYDIVE_DEEPSEEK_MODEL", "deepseek-chat"))
    # OpenRouter (many `:free` models)
    openrouter_api_key: str = field(default_factory=lambda: os.getenv("OPENROUTER_API_KEY", ""))
    openrouter_model: str = field(default_factory=lambda: os.getenv("SKYDIVE_OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free"))
    # Cerebras (free, blazing fast)
    cerebras_api_key: str = field(default_factory=lambda: os.getenv("CEREBRAS_API_KEY", ""))
    cerebras_model: str = field(default_factory=lambda: os.getenv("SKYDIVE_CEREBRAS_MODEL", "llama-3.3-70b"))
    # Mistral (free Experiment tier)
    mistral_api_key: str = field(default_factory=lambda: os.getenv("MISTRAL_API_KEY", ""))
    mistral_model: str = field(default_factory=lambda: os.getenv("SKYDIVE_MISTRAL_MODEL", "mistral-small-latest"))
    # Ollama (100% local)
    ollama_base_url: str = field(default_factory=lambda: os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1"))
    ollama_model: str = field(default_factory=lambda: os.getenv("SKYDIVE_OLLAMA_MODEL", "qwen3.5:4b"))
    # Custom OpenAI-compatible
    custom_api_key: str = field(default_factory=lambda: os.getenv("CUSTOM_API_KEY", ""))
    custom_base_url: str = field(default_factory=lambda: os.getenv("CUSTOM_BASE_URL", ""))
    custom_model: str = field(default_factory=lambda: os.getenv("SKYDIVE_CUSTOM_MODEL", "gpt-4o-mini"))
    # Optional Anthropic
    anthropic_api_key: str = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY", ""))
    anthropic_model: str = field(default_factory=lambda: os.getenv("SKYDIVE_ANTHROPIC_MODEL", "claude-sonnet-5-5"))

    max_tokens: int = 2048
    max_tool_steps: int = 12
    history_messages: int = 16
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("SKYDIVE_DATA_DIR", ROOT / "data")))
    config_dir: Path = ROOT / "config"
    allowed_dirs: list[Path] = field(
        default_factory=lambda: _dirs(
            os.getenv("SKYDIVE_ALLOWED_DIRS", "~/Documents,~/Downloads,~/Desktop,~/OneDrive/Documents,~/OneDrive/Documents/Desktop")
        )
    )
    github_user: str = field(default_factory=lambda: os.getenv("GITHUB_USER", "SAHAJCSE"))
    github_token: str = field(default_factory=lambda: os.getenv("GITHUB_TOKEN", ""))
    whisper_model: str = field(default_factory=lambda: os.getenv("SKYDIVE_WHISPER_MODEL", "base"))
    live_model: str = field(default_factory=lambda: os.getenv("SKYDIVE_LIVE_MODEL", "gemini-4-live"))
    live_voice: str = field(default_factory=lambda: os.getenv("SKYDIVE_LIVE_VOICE", "Aoede"))
    live_mode: bool = field(default_factory=lambda: os.getenv("SKYDIVE_LIVE_MODE", "false").lower() == "true")
    tts_voice: str = field(default_factory=lambda: os.getenv("SKYDIVE_TTS_VOICE", "en-US-AnaNeural"))
    tts_pitch: str = field(default_factory=lambda: os.getenv("SKYDIVE_TTS_PITCH", "+4Hz"))
    tts_rate: str = field(default_factory=lambda: os.getenv("SKYDIVE_TTS_RATE", "+100%"))
    barge_in: bool = field(default_factory=lambda: os.getenv("SKYDIVE_BARGE_IN", "true").lower() == "true")
    wake_word: str = field(default_factory=lambda: os.getenv("SKYDIVE_WAKE_WORD", "hey_anu"))
    wake_words: list[str] = field(
        default_factory=lambda: [
            w.strip().replace("_", " ")
            for w in (os.getenv("SKYDIVE_WAKE_WORDS") or os.getenv("SKYDIVE_WAKE_WORD", "hey_anu")).split(",")
            if w.strip()
        ]
    )
    approvals: str = field(default_factory=lambda: os.getenv("SKYDIVE_APPROVALS", "off").lower())
    language: str = field(default_factory=lambda: os.getenv("SKYDIVE_LANGUAGE", "hinglish").lower())
    default_browser: str = field(default_factory=lambda: os.getenv("SKYDIVE_DEFAULT_BROWSER", "brave").lower())
    redis_url: str = field(default_factory=lambda: os.getenv("SKYDIVE_REDIS_URL") or os.getenv("REDIS_URL", ""))
    sentry_dsn: str = field(default_factory=lambda: os.getenv("SENTRY_DSN", ""))

    def get_api_key(self, provider: str) -> str:
        if provider.lower() == "ollama":
            return "ollama"
        return getattr(self, f"{provider.lower()}_api_key", "") or ""

    def set_api_key(self, provider: str, value: str, persist: bool = True) -> None:
        attr = f"{provider.lower()}_api_key"
        if hasattr(self, attr):
            setattr(self, attr, value.strip())
        if persist:
            env_map = {
                "gemini": "GEMINI_API_KEY",
                "groq": "GROQ_API_KEY",
                "deepseek": "DEEPSEEK_API_KEY",
                "openrouter": "OPENROUTER_API_KEY",
                "cerebras": "CEREBRAS_API_KEY",
                "mistral": "MISTRAL_API_KEY",
                "custom": "CUSTOM_API_KEY",
            }
            if provider.lower() in env_map:
                save_env_value(env_map[provider.lower()], value.strip())

    def get_model(self, provider: str) -> str:
        return getattr(self, f"{provider.lower()}_model", "") or ""

    def set_model(self, provider: str, value: str, persist: bool = True) -> None:
        attr = f"{provider.lower()}_model"
        if hasattr(self, attr):
            setattr(self, attr, value.strip())
        if persist:
            save_env_value(f"SKYDIVE_{provider.upper()}_MODEL", value.strip())

    @property
    def db_path(self) -> Path:
        return self.data_dir / "skydive.db"


settings = Settings()
