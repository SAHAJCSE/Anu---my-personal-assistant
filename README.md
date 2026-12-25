# Anu (`SKYDIVE`)

Fast, low-RAM Windows desktop AI assistant with a rounded floating topbar, live captions, Gemini Live voice-to-voice, screen vision, workspace integrations, and a fullscreen **`Ctrl + Alt + H`** Cyber HUD.

---

## Highlights

- **Floating Glass Topbar** — Sleek rounded capsule (`Liquid Glass`, `Mac Island Dark`, `White Minimal`) with adjustable opacity, static **Anu** logo, smooth hover/click transitions, and instant state morphs.
- **Fast Voice → Captions & Gemini Live** — Defaults to fast voice-to-captions (`Voice → STT → Brain → Captions`) for low RAM and snappy responses, plus **`Ctrl + Shift + L`** for bidirectional **Gemini Live** voice-to-voice.
- **Cyber HUD Dashboard (`Ctrl + Alt + H`)** — Lazily loaded fullscreen HUD showing live CPU/RAM/network/drive telemetry, 3D per-core history, battery status, clock, interactive Siri-style plasma orb, connected workspace accounts, and quick dock controls.
- **Screen Vision & Scanner Overlay** — Normalized coordinate screen understanding for clicking web feeds, videos, cards, and UI elements, paired with an animated edge-scanner HUD and target-lock reticle.
- **Workspace Integrations** — Built-in **Gmail**, **Google Calendar**, **Google Drive**, and **Microsoft To Do** tools and standalone window/account setup inside **Settings**.
- **History & Upgraded Settings** — Step through committed commands and executed actions one by one (`Ctrl + H`), or configure models, live voice, integrations, glass opacity, and `.env` keys in **Settings** (`Ctrl + ,`).
- **Instant Local Execution (`<50 ms`)** — Opens apps (`chrome`, `vscode`, `notepad`), site searches (`"Open Amazon and search for iPhone 17"`), YouTube/Spotify playback, volume/brightness/Wi-Fi/Bluetooth controls, and browser tabs locally with single-launch deduplication.

---

## Quick Start

> Requires Windows 10/11 and Python 3.10+.

```powershell
# 1. Create and activate virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install core dependencies (add requirements-voice.txt for optional voice/audio extras)
pip install -r requirements.txt

# 3. Run initial setup wizard (first time)
python main.py --setup

# 4. Start floating topbar UI
python main.py --topbar
```

Other launch modes:
- `python main.py` — Terminal chat
- `python main.py --voice` — Terminal voice mode
- `python main.py --doctor` — Environment & API health check

---

## Keyboard Shortcuts

| Shortcut | Action |
|---|---|
| `Ctrl + Alt + H` | Toggle fullscreen **Cyber HUD Dashboard** |
| `Ctrl + Shift + L` | Start / stop **Gemini Live** voice-to-voice |
| `Ctrl + M` | Single voice listen (text prompt / YouTube / actions) |
| `Ctrl + Space` | Toggle fast hands-free voice listening |
| `Ctrl + Space + M` | Mute / unmute microphone |
| `Ctrl + H` | Open committed **History** viewer |
| `Ctrl + ,` | Open / close **Settings** (or right-click topbar) |
| `Esc × 2` / `✕` | Cancel active task or close open panels |

---

## Configuration (`.env`)

Configure keys visually via **Settings → Brain & API / `.env` Editor**, or place a `.env` file in the repository root:

```env
SKYDIVE_PROVIDER=gemini
GEMINI_API_KEY=your_api_key_here
SKYDIVE_GEMINI_MODEL=gemini-3.5-flash-lite
SKYDIVE_LANGUAGE=hinglish
SKYDIVE_DEFAULT_BROWSER=brave
```

Supported providers include **Gemini** (default), **Groq**, **OpenRouter**, **Cerebras**, **DeepSeek**, **Mistral**, **Ollama**, and OpenAI-compatible endpoints.

---

## Development & Tests

```powershell
# Run full test suite
.\.venv\Scripts\python.exe -m pytest -q

# Optional: build Windows installer executable
.\.venv\Scripts\python.exe build_exe.py
```
