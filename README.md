# SKYDIVE - your personal AI operating companion

A modular, local-first Jarvis-style assistant: Gemini (brain, swappable) + SQLite memory + permission-gated tools
(desktop, files, terminal, GitHub, tasks/reminders) + optional voice (Hinglish/English).

## 0. About "DeskDive"
I searched for a platform called DeskDive and found no product matching "an app you give an API key to and it
connects". The nearest names (Deskive, DeskSense, Desk Director, Deepdesk) are team-workspace / customer-support
tools, not a local desktop-agent framework. I did **not** assume any DeskDive features.
So SKYDIVE is **platform-independent**: it talks directly to the Gemini API with your key (Claude is an optional alternative). If you have a link or docs
for DeskDive, send them and I'll write an adapter (`skydive/tools/` is built for that).

## 1. Quick start (5 minutes)
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                    # then paste your GEMINI_API_KEY into .env
python main.py --doctor                                 # checks Python, Gemini key (real call), folders, GitHub, mic
python main.py                                          # text chat
```
Voice (optional): `pip install -r requirements-voice.txt` then `python main.py --voice` (use headphones).

Free Gemini key: https://aistudio.google.com/apikey . Model is `gemini-flash-latest` by default; change it with
`SKYDIVE_GEMINI_MODEL` in `.env`. Free tier has rate limits: SKYDIVE auto-retries 429/503 with backoff.
To use Claude instead: `pip install anthropic`, set `SKYDIVE_PROVIDER=anthropic` and `ANTHROPIC_API_KEY`.

Edit `config/profile.yaml` (about you), `config/apps.yaml` (apps SKYDIVE may launch),
`config/seed_projects.yaml` (starter project list, loaded once), and `SKYDIVE_ALLOWED_DIRS` in `.env`.

## 2. Architecture
```
main.py ─ text REPL / --voice / --doctor
 skydive/
  agent.py        provider-agnostic tool loop (streaming, 8-step cap, history trim)
  providers.py    GeminiProvider (default) + AnthropicProvider (optional), retry on rate limits
  prompts.py      personality + profile + live memory -> system prompt
  memory.py       SQLite: facts, projects/learning, tasks, reminders, chat recap (rejects secrets)
  permissions.py  path allow-list, shell classifier, confirmation Gate
  scheduler.py    background reminder thread
  voice.py        faster-whisper STT, edge-tts TTS, wake word, barge-in
  tools/          desktop, files, shell, tasks, github, memory_tools, devtools  (27 tools)
```
Add a tool = one decorated function in `skydive/tools/` (see any file there).

## 3. Native vs external
| Capability | Where it comes from | Cost |
|---|---|---|
| Reasoning, coding help, Hinglish | **Gemini API** (external, your key; generous free tier) | free tier / pay-per-use |
| Memory, tasks, reminders, projects | **Native** (local SQLite) | free |
| Desktop open app/URL/file, files, terminal | **Native** (Python stdlib) | free |
| GitHub repos/commits/README | **External** public GitHub REST API (token optional) | free |
| Speech-to-text | faster-whisper (local, open source) | free |
| Text-to-speech | edge-tts (needs internet) or pyttsx3 (offline fallback) | free |
| Wake word | openwakeword (open source); ships "hey jarvis" | free |

## 4. Security model
- **No delete tool exists.** Destructive shell commands (rm, del, format, sudo, git reset --hard, force push...) are blocked.
- Reads/writes only inside `SKYDIVE_ALLOWED_DIRS`; `.env`, `.ssh`, key files and password-like names are always blocked.
- Side effects (open, write, move, run non-read-only command) ask you `[y/n/a]`. File writes, moves and shell
  commands never offer "always". Confirmations are keyboard-only, even in voice mode, so voice can't approve itself.
- No pipes/redirects/`shell=True`; one plain command at a time, 60 s timeout.
- Memory refuses passwords, API keys, OTPs, card/ID-like numbers. `.env` and `data/` are git-ignored.
- Real limit: approval prompts are your last line of defence - read the command before pressing `y`.

## 5. Honest limitations
- **Voice code is untested on real audio hardware** (built without a microphone). Run `--doctor`, test in text first,
  then voice. Whisper `small` handles Hinglish reasonably, not perfectly.
- Default wake word is "hey jarvis" (pre-trained). A custom "hey skydive" needs training an openwakeword model.
- Barge-in uses mic volume, so speakers cause self-interruption: use headphones or set `SKYDIVE_BARGE_IN=false`.
- It controls apps by launching them; it does not click/type inside other apps (GUI automation is a later phase).
- No Gmail/Calendar yet; connect those via MCP or their APIs in a later phase.
- Verified here: 49 unit tests (permissions, memory, tools, agent loop, Gemini request/response handling against a fake
  client using the real SDK types). The **live Gemini call was not made** (no key here) and voice needs your hardware:
  `python main.py --doctor` does the live check. Gemini model names change often; if the default is rejected, set
  `SKYDIVE_GEMINI_MODEL` to a model listed in AI Studio.
- Gemini free tier may use your prompts to improve Google products, so avoid pasting private data; paid tier does not.

## 6. Build plan status
1. Platform analysis - done (see section 0, 3). 2. Personality - `prompts.py` + `profile.yaml`. 3. Memory - done.
4. Voice - implemented, needs your hardware test. 5. Desktop automation - launch/open/files/shell done; GUI control not yet.
6. Dev workflows - GitHub, project_scan, run_command. 7. Productivity - tasks, reminders, daily_briefing, project tracking.
8. Testing - `pytest -q`.
Next ideas: Google Calendar/Gmail via MCP, small web dashboard, GUI automation (pyautogui) behind the same Gate,
scheduled morning briefing, embeddings-based memory search.

## 7. Try these
- "Aaj ka plan bana de" - "AIToolHub repo ka summary de" - "Downloads folder organize kar (preview first)"
- "30 min baad reminder: DSA practice" - "VS Code kholo" - "FinTrack ka status: shipped"
