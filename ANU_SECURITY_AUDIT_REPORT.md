# Anu (SKYDIVE) — Comprehensive Security Audit Report

**Audit Date:** 2026-12-21  
**Target Repository:** `https://github.com/SAHAJCSE/Anu---my-personal-assistant.git` (local workspace: `c:\Users\Dell\Downloads\skydive\skydive`)  
**Platform Tested:** Windows 11 (NTFS, Python `3.13.16` in `.venv`)  
**Auditor Role:** Principal Application Security Engineer / Python & Windows Security Specialist  

> **Confidentiality note:** No real API keys, tokens, passwords, or private `.env` values are included anywhere in this report.

---

## 1. Executive Summary

A full manual source-code review, static analysis (`bandit`), dependency vulnerability scan (`pip-audit`), secret scan (`detect-secrets` + Git history & SQLite DB audit), Windows ACL check, dynamic adversarial testing (`pytest`), and latency overhead benchmark were performed against the entire Anu desktop assistant repository.

- **Confirmed Vulnerabilities Identified & Fixed:** **16** (**0 Critical**, **3 High**, **7 Medium**, **6 Low**) — plus **5 Informational / Accepted Residual Risks** documented transparently.
- **Automated Scans:**
  - `bandit`: **0 HIGH, 0 MEDIUM, 90 LOW** across `6,871` LOC (after fixes; baseline was 0/0/89 across `6,669` LOC).
  - `pip-audit 2.10.1`: **77 packages scanned, 0 known vulnerabilities found** (`exit 0`).
  - `detect-secrets 1.5.0`: **0 secret findings** in working tree (excluding `.venv/`, `.git/`, `data/`, `.env`).
  - Git history scan: **1 synthetic test match** (`tests/test_memory.py` in commit `3b22fdc`, dummy string testing `reject_secrets()`); **0 real credentials**.
  - Local SQLite DB (`data/skydive.db`) & logs (`data/anu_metrics.log`): **0 secret hits** across all 6 tables (535 chat messages checked) and log file.
- **Final Test Results:** **`232 passed in 11.33s`** (`0 failed`, `0 skipped`), including **`110` new adversarial/security tests** in `tests/test_security_audit.py`.
- **Note on initial test failures:** The first security test run caught **2 additional real bugs** in the initial patches (`shlex.split(..., posix=True)` stripping Windows backslashes before binary basename extraction, and `open_site()` turning `"javascript:alert(1).com"` into `"https://javascript:alert(1).com"`), plus 1 test mocking incompatibility (`iter_lines(chunk_size=...)`). All were fixed and retested to 100% pass.

---

## 2. Repository Architecture

```mermaid
flowchart LR
  Mic["Microphone / User Input"] --> Voice["voice.py (VAD / Edge-TTS / pygame)"]
  Voice --> Ctrl["controller.py (Orchestrator & Event Queue)"]
  UI["topbar.py + ui_widgets.py (Tkinter + Win11 Acrylic)"] <--> Ctrl
  Ctrl --> Router["command_router.py (Deterministic Parser <1ms)"]
  Router --> Tab["tab_control.py (IUIAutomation Tab Control)"]
  Router --> Sys["system_control.py (WASAPI / SBC / WinRT / WNF)"]
  Router --> Music["music_service.py (yt-dlp + PyAV)"]
  Ctrl --> Agent["agent.py + prompts.py"]
  Agent --> Prov["providers.py (Gemini / Groq / DeepSeek / OpenRouter / Cerebras / Mistral / Custom)"]
  Agent --> Tools["tools/* (desktop, files, shell, gui, github, devtools, math, tasks, memory, system)"]
  Tools --> Perm["permissions.py (Gate + check_path + classify_command)"]
  Ctrl --> Mem["memory.py (SQLite data/skydive.db)"]
  Ctrl --> Tel["telemetry.py (data/anu_metrics.log)"]
```

**Languages & Frameworks:** Python 3.13, Tkinter (GUI), Windows Win32/COM/WinRT APIs, PowerShell bridges, Batch launchers (`.bat`), YAML config, SQLite storage.  
**Entry Points:** `main.py` (`--topbar`, `--voice`, `--doctor`, CLI chat), `start_topbar.bat`, `play.bat`, `play_youtube.py`.

---

## 3. Threat Model

| Trust Boundary | Untrusted Input | Protected Asset | Primary Threat |
|---|---|---|---|
| **TB1: Mic / Voice / Text** | Spoken commands, Hinglish transcripts, ambient TV/YouTube audio | Windows OS, user files | Command injection, unintended destructive actions, false wake triggers |
| **TB2: External Web / Files / Window Titles** | Browser tab titles, READMEs, web search results, `package.json`, `yt-dlp` metadata | Agent tool runner, `.env`, API keys | Indirect prompt injection, SSRF/unsafe URL schemes, symlink escapes |
| **TB3: AI Provider Responses** | LLM text, tool calls & malformed arguments | Local shell, GUI automation, GitHub API | Arbitrary command execution via LOLBins, path traversal, error-body key leakage |
| **TB4: Local Storage & Network** | SQLite DB, `.env`, metrics logs, custom endpoints | API keys, user privacy | Plaintext credential retention, cleartext HTTP key transmission, unbounded log growth |
| **TB5: Desktop Automation / GUI** | Window focus shifts, multiple tabs, rapid clicks, concurrent threads | Active user work/tabs | Wrong-tab close, ambiguous window close, race conditions, UI lockup |

---

## 4. Files and Modules Inspected

Every non-vendor file in the repository was read and audited:
- **Core:** `main.py`, `play_youtube.py`, `play.bat`, `start_topbar.bat`, `.gitignore`, `.env.example`, `requirements.txt`, `requirements-voice.txt`, `config/apps.yaml`, `config/profile.yaml`, `config/seed_projects.yaml`
- **Package `skydive/`:** `agent.py`, `command_router.py`, `config.py`, `context.py`, `controller.py`, `doctor.py`, `memory.py`, `music_service.py`, `permissions.py`, `prompts.py`, `providers.py`, `scheduler.py`, `startup.py`, `system_control.py`, `tab_control.py`, `telemetry.py`, `timeparse.py`, `topbar.py`, `ui_widgets.py`, `voice.py`
- **Tools `skydive/tools/`:** `__init__.py`, `desktop.py`, `devtools.py`, `files.py`, `github.py`, `gui.py`, `math_tools.py`, `memory_tools.py`, `shell.py`, `system_tools.py`, `tasks.py`
- **Tests `tests/`:** All existing tests plus new `tests/test_security_audit.py`

*(Real `.env` contents were intentionally never printed or copied into reports.)*

---

## 5. Tools Executed and Versions

| Tool | Version | Scope | Outcome |
|---|---|---|---|
| `bandit` | installed in scratch venv (`py 3.13`) | `skydive/`, `main.py`, `play_youtube.py` | Baseline: `0H / 0M / 89L` (`6,669` LOC). After fixes: `0H / 0M / 90L` (`6,871` LOC) |
| `pip-audit` | `2.10.1` | Full `.venv` freeze (77 packages) | **`0` known vulnerabilities** (`exit 0`) |
| `detect-secrets` | `1.5.0` | Repo working tree (excl. `.venv`, `.git`, `data/`, `.env`) | **`0` secret findings** |
| `pytest` | `9.2.0` | Full unit + integration + security suite | **`232 passed in 11.33s`** (`0 failed`) |
| `icacls` | Windows built-in | `.env`, `data/skydive.db` | Restricted to `SYSTEM`, `Administrators`, `Dell` |
| `git log` / `git ls-files` | Git | History & tracking verification | `.env`, `data/`, `.venv/` untracked; 1 dummy test string in `tests/test_memory.py` |

**Tools NOT available locally (documented transparently):** `semgrep`, `gitleaks`, `safety`, and `pytest-cov` were not pre-installed. `coverage` was installed in the scratch venv, though full project pytest ran from `.venv` cleanly (`pytest` only).

---

## 6. Test Execution Summary

| Metric | Count |
|---|---|
| Total test cases collected & executed | **232** |
| New security/adversarial test cases (`tests/test_security_audit.py`) | **110** |
| Existing regression tests | **122** |
| **Passed** | **232** |
| **Failed** | **0** (5 failed on initial run before fixing real bugs; all fixed & retested) |
| **Blocked / Skipped** | **0** (symlink test executed cleanly or skipped only if OS privilege unavailable — ran & passed here) |

See [SECURITY_TEST_CASES.md](file:///c:/Users/Dell/Downloads/skydive/skydive/SECURITY_TEST_CASES.md) for the complete inventory.

---

## 7. Vulnerability Breakdown by Severity

| Severity | Found | Fixed & Retested | Residual / Blocked |
|---|---|---|---|
| **Critical** | 0 | 0 | 0 |
| **High** | **3** | **3** | 0 |
| **Medium** | **7** | **7** | 0 |
| **Low** | **6** | **6** | 0 |
| **Informational** | **5** | — | 5 (documented below) |

Full root-cause, change details, and retest evidence are in [SECURITY_FIXES.md](file:///c:/Users/Dell/Downloads/skydive/skydive/SECURITY_FIXES.md).

### Summary of Confirmed Findings
1. **VULN-01 (High)** — PowerShell command injection in `type_text()` Unicode clipboard fallback (`skydive/tools/gui.py`). **Fixed & retested.**
2. **VULN-02 (High)** — Command classification bypass via full Windows path (`posix=True` stripping `\`), missing `%`/`^`/newline operators, and missing Windows shells/LOLBins (`skydive/permissions.py`). **Fixed & retested.**
3. **VULN-03 (High)** — Unquoted `%1` batch injection in `play.bat` and missing `urlparse`/`--` separator in `play_youtube.py`. **Fixed & retested.**
4. **VULN-04 (Medium)** — Indirect prompt injection surface via raw `active_win` title & missing untrusted-data policy in `skydive/prompts.py`. **Fixed & retested.**
5. **VULN-05 (Medium)** — Missing provider secret regexes (Gemini `AIza`/`AQ.`, Groq, Anthropic, AWS, Slack, JWT) and plaintext persistence in `log_message`, `add_task`, `add_reminder` (`skydive/memory.py`, `skydive/tools/tasks.py`). **Fixed & retested.**
6. **VULN-06 (Medium)** — Sensitive path check bug (`".config/gcloud"` never matched `p.parts`), missing `.env.*`/`.git/config`/`skydive.db`, and symlink checks missing in `organize_folder` & `project_scan`. **Fixed & retested.**
7. **VULN-07 (Medium)** — URL scheme validation gaps in `open_site()`, `fetch_leetcode_potd()`, and `music_service.py`. **Fixed & retested.**
8. **VULN-08 (Medium)** — Cleartext HTTP allowed for remote `CUSTOM_BASE_URL`, unredacted HTTP error bodies, and missing streaming byte cap in `skydive/providers.py`. **Fixed & retested.**
9. **VULN-09 (Medium)** — GitHub REST API path/query injection via unvalidated `user` and `repo` (`skydive/tools/github.py`). **Fixed & retested.**
10. **VULN-10 (Medium)** — CPU/RAM DoS via chained exponents and deep AST nesting in `calculate()` (`skydive/tools/math_tools.py`). **Fixed & retested.**
11. **VULN-11 (Low)** — `open_app()` validated `raw` only, not `apps.yaml` target; hardened with `_bin_ok()` and `shutil.which()`. **Fixed & retested.**
12. **VULN-12 (Low)** — `_winrt_get_radio`/`_winrt_set_radio` lacked runtime allowlist; `connect_wifi` lacked 32-char & `%`/`^`/`-` checks (`skydive/system_control.py`). **Fixed & retested.**
13. **VULN-13 (Low)** — Non-atomic `.env` write and unvalidated key name in `save_env_value()` (`skydive/config.py`). **Fixed & retested.**
14. **VULN-14 (Low)** — Ambiguous short partial match in `close_window()` (`skydive/tools/gui.py`). **Fixed & retested.**
15. **VULN-15 (Low)** — Unbounded `anu_metrics.log` + raw query logging (`telemetry.py`), unescaped single quotes in PowerShell shortcut creation (`startup.py`), wrong model label & unredacted error in `doctor.py`. **Fixed & retested.**
16. **VULN-16 (Low)** — Temp file `.skydive-tmp` leak on write failure (`skydive/tools/files.py`). **Fixed & retested.**

---

## 8. Performance Impact of Security Controls

Measured over 500 iterations each (`time.perf_counter_ns()`):

| Security Check | P50 Latency | P95 Latency |
|---|---|---|
| `classify_command("git status")` | `0.0628 ms` | `0.0858 ms` |
| `classify_command(r"C:\Windows\System32\taskkill.exe /f /im explorer.exe")` | `0.1579 ms` | `0.3254 ms` |
| `check_path(allowed_file)` | `1.2823 ms` | `3.4891 ms` |
| `redact_secrets(clean_text)` | `0.0202 ms` | `0.0247 ms` |

Zero measurable slowdown to Anu's voice-to-action or floating bar responsiveness.

---

## 9. Dependency Audit

- **Scanner:** `pip-audit 2.10.1` against exact `.venv` `pip freeze` (77 installed packages).
- **Result:** **0 known CVEs / vulnerabilities.**
- **Supply-chain note:** `requirements.txt` and `requirements-voice.txt` use `>=` lower bounds rather than pinned hashes/versions (see Recommendations).

---

## 10. Privacy & Windows Permissions Assessment

- **Admin privileges:** Anu runs as standard user (`DESKTOP-77BERV0\Dell`), **not** elevated.
- **Autostart persistence:** `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\SKYDIVE` (per-user scope, no HKLM changes).
- **Single-instance lock:** `Local\AnuDesktopAgentMutex` (current logon session only).
- **Raw microphone audio:** Held strictly in memory; **never** written to disk.
- **Temporary TTS audio:** Created with `tempfile.mkstemp(suffix=".mp3")` and deleted on playback completion or interrupt.
- **NTFS ACLs:** `.env` and `data\skydive.db` are accessible only to `SYSTEM`, `Administrators`, and `Dell`.
- **Cloud data flows (transparency):**
  - Voice audio / screenshots (`see_screen`) / chat prompts are sent to the configured AI provider (Google Gemini by default over TLS).
  - Spoken reply text is sent to Microsoft `edge-tts` over TLS/WSS.
  - YouTube queries are sent to YouTube via `yt-dlp`.

---

## 11. Remaining Risks (Informational / Accepted)

1. **`approvals=off` (User Preference):** Auto-approval allows Anu to run desktop/GUI tools (including `press_key` / `click_at`) without prompting per action. Users who handle sensitive sessions should consider switching **Settings → Permissions → Auto-Approve** off when browsing banking/admin portals.
2. **Cloud Vision (`see_screen`):** Full primary monitor screenshots are transmitted to the active LLM provider; sensitive windows (password managers, `.env` open in an editor) will be visible if `see_screen` is invoked.
3. **Undocumented Windows APIs:** `SetWindowCompositionAttribute` (Acrylic blur in `ui_widgets.py`) and `NtUpdateWnfStateData` (DND in `system_control.py`) are undocumented and may change in future Windows builds (both fail gracefully).
4. **Unpinned Dependency Ranges:** `requirements.txt` uses `>=` rather than a lockfile (`pip-compile` / `requirements.lock`).
5. **Local Tools Scanners Unavailable:** `semgrep`, `gitleaks`, and `safety` were not installed in this environment.

---

## 12. Recommendations

1. Generate a pinned lockfile (`pip freeze > requirements.lock`) before distributing builds or running CI.
2. Consider using Windows DPAPI / `keyring` to encrypt API keys at rest instead of plaintext `.env`.
3. Add a pause/privacy toggle or window-title exclusion list before calling `see_screen`.
4. Rotate any real API keys if you ever paste them into chat messages, GitHub issues, or screenshots (none were found in Git history or `data/skydive.db`).
5. Optionally add a GitHub Actions workflow running `pytest`, `bandit`, and `pip-audit` on every push.

---

## 13. Exact Commands to Reproduce

```powershell
# 1. Run full regression + security test suite (232 tests)
.\.venv\Scripts\python.exe -m pytest -q

# 2. Run Bandit static analysis (using scratch/installed venv)
bandit -r skydive main.py play_youtube.py

# 3. Run pip-audit against installed dependencies
.\.venv\Scripts\python.exe -m pip freeze > freeze.txt
pip-audit -r freeze.txt

# 4. Run detect-secrets on working tree
detect-secrets scan --exclude-files '(\.venv|\.git|data/|\.env$)'

# 5. Restart Anu floating bar
.\.venv\Scripts\pythonw.exe main.py --topbar
```
