# Anu AI (`SKYDIVE`) — Fast Windows Desktop AI Assistant

**Anu** is a lightweight, ultra-responsive Windows desktop AI companion with a floating Dynamic Island-style UI, real-time voice & live captions, `<50 ms` deterministic app/site launching, native Windows mouse & UI Automation, and local SQLite memory.

---

## Key Features

- **Floating Pill UI & Dynamic Live Captions**
  - Clean, borderless floating topbar (`python main.py --topbar`) with smooth state transitions (`Idle`, `Listening`, `Understanding`, `Working`, `Completed`, `Music`).
  - Live captions appear only during real microphone activity and dynamically expand in width and height as conversation context grows.
  - Right-click anywhere on Anu's pill to open **Settings**, including a built-in **`.env` Key & File Editor**.

- **Instant Local Execution (`<50 ms`, Zero LLM Wait)**
  - Recognizable commands execute immediately without waiting for an AI round-trip:
    - **Apps & Folders**: `"open whatsapp"`, `"open vs code"`, `"open chrome"`, `"open downloads"`
    - **Websites & Multi-Tasking**: `"open gfg and codechef and codeforces and youtube"`, `"open my portfolio"`
    - **WhatsApp Chats**: `"open mom chat in whatsapp"`
    - **System Controls**: `"volume 50"`, `"brightness 80"`, `"open task manager"` (`Ctrl+Shift+Esc`), `"take screenshot"`, `"paste"`

- **Real-Time Voice (Hinglish, English & Hindi)**
  - Powered by local `faster-whisper` / Gemini STT + natural `edge-tts` voices with background noise cancellation.
  - Routine opening/action commands run silently without unnecessary speech, while Q&A and conversation stay short and snappy.
  - **Auto-ends on silence** when no speech is detected, or interrupt immediately via `Esc`, `Enter` mid-conversation, or the red **Stop (`■`)** button.

- **Real Windows Mouse & UI Automation**
  - Native Windows `user32` mouse control + Windows UI Automation (`click_ui_element`) for clicking buttons by name (e.g., `"click play"`, `"click at 500, 300"`, `"double click"`, `"scroll down"`).

- **PIN-Protected Windows Power Control**
  - **Sleep**: `"sleep my laptop"` (`Win+X` → `U` → `S`)
  - **Lock**: `"lock my pc"`
  - **Shut Down (Secured with `6767`)**: `"shut down my pc 6767"` (or say `"shut down"` and confirm with `6767` in voice or text) executes `Win+X` → `U` → `U`.

- **Animated Setup Wizard & Standalone `.exe`**
  - Interactive 4-step animated onboarding GUI (`python main.py --setup` or `dist/AnuSetup.exe`) that walks through how Anu works, configures your `.env` provider/key/language, tests your microphone, and optionally creates a Desktop shortcut and Startup entry.

---

## Keyboard & Mouse Controls

| Control | Action |
|---|---|
| **`Ctrl + Space`** | Start / toggle live voice listening anywhere (auto-ends on silence) |
| **`Esc`** or **Stop (`■`)** | Immediately stop listening, speech playback, or active task |
| **`Enter`** *(mid-convo)* | End an active live voice conversation |
| **`Ctrl + Space + M`** | Mute / unmute microphone globally |
| **`Ctrl + M`** | Single-turn voice listen |
| **`Right-Click` on Anu** | Open Settings & `.env` editor |
| **`Ctrl + ,`** | Toggle Settings window |

---

## Quick Start

### Option 1: Standalone Windows Executable
Run **`dist\AnuSetup.exe`** to launch the animated Setup & Tour wizard, save your API key to `.env`, and start Anu automatically.

### Option 2: Run from Source (Python 3.10+)

1. **Create & activate a virtual environment**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

2. **Install dependencies**
   ```powershell
   pip install -r requirements.txt
   pip install -r requirements-voice.txt
   ```

3. **Run the Animated Setup Wizard**
   ```powershell
   python main.py --setup
   ```

4. **Launch Anu Floating Topbar**
   ```powershell
   python main.py --topbar
   ```

Other modes:
- `python main.py` — Text CLI chat
- `python main.py --voice` — Voice-only CLI mode
- `python main.py --doctor` — System, microphone, and API health check

---

## Configuration (`.env`)

You can configure keys directly inside **Settings → `.env`** in the UI, or edit `.env` in the project root:

```env
SKYDIVE_PROVIDER=gemini
GEMINI_API_KEY=your_api_key_here
SKYDIVE_GEMINI_MODEL=gemini-3.5-flash-lite
SKYDIVE_LANGUAGE=hinglish
SKYDIVE_DEFAULT_BROWSER=brave
```

Supported providers: `gemini` (default), `groq`, `deepseek`, `openrouter`, `cerebras`, `mistral`, `ollama`, and `custom` (OpenAI-compatible), with optional automatic fallback on rate limits.

---

## Building the Windows `.exe`

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\.venv\Scripts\python.exe build_exe.py
```

Output executable: `dist\AnuSetup.exe`

---

## Running Tests

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_voice_and_topbar.py tests/test_anu_optimizations.py tests/test_anu_2_real_time_and_email.py -q
```

---

## ANU 2.0 Modules

- **Real-Time Computer-Use Engine** (`skydive/computer_use.py`): `ScreenStream` (adaptive sampling & change detection), `VisualPerception`, `WindowManager`, `ActionExecutor` (UIA -> Win32 -> Visual/OCR -> Coords + manual takeover detection), `ActionPlanner`, `ApprovalManager`, and `TaskStateManager`.
- **WhatsApp Automation Skill** (`skydive/whatsapp_skill.py`, `skydive/tools/whatsapp_tools.py`): Search chats, disambiguate contacts, verify opened chat headers, and gate message sending / voice & video calls behind explicit authorization.
- **Email Intelligence** (`skydive/email_agent.py`, `skydive/tools/email_tools.py`): Voice/text email drafting, refinement, summarization, DPAPI-encrypted OAuth `TokenStore`, `GmailProvider`, `OutlookProvider` (with browser fallback), and a minimal floating Email Composer & Preview UI.
