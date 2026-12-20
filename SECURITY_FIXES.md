# Anu — Security Fixes & Remediation Log

All 16 confirmed vulnerabilities discovered during the 2026-12-21 audit have been patched with minimal, targeted changes preserving Anu's existing UI, branding, and features. Each fix is covered by automated regression tests in [test_security_audit.py](file:///c:/Users/Dell/Downloads/skydive/skydive/tests/test_security_audit.py) (**232/232 tests passing**).

---

### VULN-01 · HIGH — PowerShell Command Injection in `type_text()` Unicode Fallback
- **File:** [gui.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/tools/gui.py)
- **Root cause:** Fallback invoked `["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value $args[0]", text]`. Under `-Command`, PowerShell concatenates trailing arguments directly as script text rather than binding `$args[0]`.
- **Fix:** Switched to `["powershell", "-NoProfile", "-Command", "$t = [Console]::In.ReadToEnd(); Set-Clipboard -Value $t"]` with `input=text`, `timeout=10`, and `CREATE_NO_WINDOW`.
- **Retest:** `SEC-B03` **PASS**.

### VULN-02 · HIGH — Command Classification Bypass & Missing Windows LOLBins
- **File:** [permissions.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/permissions.py)
- **Root cause:** `classify_command()` ran `shlex.split(command, posix=True)`, stripping Windows backslashes before checking `DESTRUCTIVE_BINARIES`; full paths like `C:\Windows\System32\taskkill.exe` bypassed the blocklist. `SHELL_OPERATORS` missed `^`, `\r`, `\n`, `\x00`, and `%VAR%`. High-risk interpreters/LOLBins (`cmd`, `powershell`, `pwsh`, `mshta`, `rundll32`, `regsvr32`, `certutil`, `bitsadmin`, `icacls`, `takeown`, `schtasks`, `sc`, `netsh`, `bcdedit`, `vssadmin`, `cipher`, `wmic`) were missing.
- **Fix:** Also split with `posix=False` to preserve backslashes before extracting basename via `_binary_basename()`, expanded `SHELL_OPERATORS`, and added restricted Windows binaries/LOLBins to `DESTRUCTIVE_BINARIES`.
- **Retest:** `SEC-B01` (29 adversarial cases) & `SEC-B02` **PASS** *(2 backslash-stripping bypasses caught on run 1 and fixed!)*.

### VULN-03 · HIGH — Batch Command Injection (`play.bat`) & `mpv` Argument Injection (`play_youtube.py`)
- **Files:** [play.bat](file:///c:/Users/Dell/Downloads/skydive/skydive/play.bat), [play_youtube.py](file:///c:/Users/Dell/Downloads/skydive/skydive/play_youtube.py)
- **Root cause:** `play.bat` passed unquoted `%1` to `python play_youtube.py`. `play_youtube.py` passed `yt-dlp` output URLs straight to `mpv` without validating scheme or `--` separator.
- **Fix:** Quoted `"%~1"` and invoked `.venv\Scripts\python.exe` in `play.bat`. Validated `urlparse(url).scheme in ('http', 'https')` with netloc & no CR/LF, added `--` separator before args, and enforced `shell=False` in `play_youtube.py`.
- **Retest:** `SEC-B05` & `SEC-B06` **PASS**.

### VULN-04 · MEDIUM — Indirect Prompt Injection Boundary Missing in System Prompt
- **File:** [prompts.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/prompts.py)
- **Root cause:** External browser tab titles (`active_win`) were interpolated verbatim into the system prompt with no trust boundary or anti-injection rule.
- **Fix:** Added explicit instruction treating window titles, web pages, search results, READMEs, files, emails, and tool outputs strictly as **untrusted data**, sanitized `\r`/`\n` + capped length (`180` chars), and fenced inside `<window_title>...</window_title>`.
- **Retest:** `SEC-D01` **PASS**.

### VULN-05 · MEDIUM — Incomplete Secret Detection & Plaintext Storage in SQLite
- **Files:** [memory.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/memory.py), [tasks.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/tools/tasks.py), [__init__.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/tools/__init__.py), [controller.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/controller.py)
- **Root cause:** `SECRET_PATTERNS` missed Gemini (`AIza...`, `AQ....`), Groq (`gsk_...`), Anthropic (`sk-ant-...`), GitHub fine-grained (`github_pat_...`), AWS (`AKIA...`), Slack (`xox...`), and JWTs. `log_message()`, `add_task()`, `add_reminder()`, and error messages did not reject or redact secrets.
- **Fix:** Expanded `SECRET_PATTERNS`, added `redact_secrets()`, enforced `reject_secrets()` in `add_task()`/`add_reminder()`, and redacted secrets in `log_message()`, tool exceptions, and controller UI error captions.
- **Retest:** `SEC-A01`–`SEC-A03`, `SEC-D02` **PASS**.

### VULN-06 · MEDIUM — Sensitive Path Bugs & Symlink Handling
- **Files:** [permissions.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/permissions.py), [files.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/tools/files.py), [devtools.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/tools/devtools.py)
- **Root cause:** `".config/gcloud"` never matched individual `Path.parts`; `.env.*`, `.git/config`, `skydive.db`, and browser DB files weren't listed. `organize_folder()` and `project_scan()` didn't skip symlinks or re-verify `check_path()` on child entries.
- **Fix:** Added `SENSITIVE_PART_PAIRS = {(".config", "gcloud"), (".git", "config")}`, expanded `SENSITIVE_NAMES`, checked `low_name.startswith(".env.")`, rejected `\x00`, capped `project_scan` reads (`200 KB`) and directory entries (`10,000`), and skipped symlinks in both tools.
- **Retest:** `SEC-F01` & `SEC-F03` **PASS**.

### VULN-07 · MEDIUM — URL Scheme & Host Validation Gaps
- **Files:** [gui.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/tools/gui.py), [music_service.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/music_service.py)
- **Root cause:** `open_site()` prepended `https://` blindly to dot-containing strings (e.g., `javascript:alert(1).com`); `fetch_leetcode_potd()` trusted `link`; `music_service.py` didn't validate `watch_url` host or `stream_url` scheme.
- **Fix:** Added scheme/colon-before-slash rejection and hostname regex `^[a-z0-9.-]+$` in `open_site()`; validated `link.startswith("/") and not link.startswith("//")` in `fetch_leetcode_potd()`; added `_is_safe_youtube_url()` and `_is_safe_http_url()` + `200`-char query cap in `music_service.py`.
- **Retest:** `SEC-E05` **PASS** *(caught `javascript:alert(1).com` bug on run 1 and fixed!)*.

### VULN-08 · MEDIUM — Cleartext HTTP API Key Transmission & Error Echo
- **File:** [providers.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/providers.py)
- **Root cause:** `CUSTOM_BASE_URL` accepted non-HTTPS URLs for remote hosts and `OpenAICompatProvider.complete()` echoed raw `resp.text[:240]` with no streaming byte cap.
- **Fix:** Enforced `https://` for all non-local `CUSTOM_BASE_URL` values (`http://` allowed only for `localhost`, `127.0.0.1`, `::1`), redacted error bodies via `redact_secrets()`, and capped SSE stream size at `2 MB`.
- **Retest:** `SEC-E01` & `SEC-E02` **PASS** *(removed unsupported `chunk_size` kwarg so existing `FakeResp` mock in `test_free_providers_and_openai_compat` passes cleanly)*.

### VULN-09 · MEDIUM — GitHub API Path Injection
- **File:** [github.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/tools/github.py)
- **Root cause:** `user` and `repo` were interpolated directly into GitHub REST API URL paths.
- **Fix:** Added `_validate_user()` and `_validate_repo()` with strict regexes rejecting traversal (`..`), query chars, and malformed owner/repo strings. Also clamped `count` to `[1, 20]`.
- **Retest:** `SEC-E03` & `SEC-E04` **PASS**.

### VULN-10 · MEDIUM — Math Expression DoS (`calculate`)
- **File:** [math_tools.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/tools/math_tools.py)
- **Root cause:** Chained exponents like `(10**10)**10` bypassed the single-node `abs(right) > 1000` check; no depth or length limits.
- **Fix:** Added `_MAX_EXPR_LEN = 200`, `_MAX_DEPTH = 24`, log10 power-growth guard (`<= 15`), result magnitude cap (`1e15`), and max 2 function args.
- **Retest:** `SEC-G01` **PASS**.

### VULN-11 · LOW — `open_app()` Defense-in-Depth
- **File:** [desktop.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/tools/desktop.py)
- **Fix:** Added `_bin_ok()` (strips directory & script extensions before checking `DESTRUCTIVE_BINARIES`), applied it to both `raw` and `apps.yaml` `target`, capped length at `120`, and preferred `shutil.which()` over `cmd /c start`.
- **Retest:** `SEC-B04` **PASS**.

### VULN-12 · LOW — Radio Helper Allowlist & Wi-Fi SSID Validation
- **File:** [system_control.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/system_control.py)
- **Fix:** Enforced `_ALLOWED_RADIO_KINDS = {"WiFi", "Bluetooth"}` at runtime in `_winrt_get_radio`/`_winrt_set_radio`, and tightened `connect_wifi()` to reject SSIDs >32 chars, leading `-`, `%`, `^`, and `\x00`.
- **Retest:** `SEC-H01` & `SEC-H02` **PASS**.

### VULN-13 · LOW — Non-Atomic `.env` Writes & Unvalidated Env Keys
- **File:** [config.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/config.py)
- **Fix:** Validated `key` against `^[A-Z][A-Z0-9_]*$`, stripped `\x00`, and switched to temp-file write + atomic `replace()` with cleanup on error.
- **Retest:** `SEC-A04` **PASS**.

### VULN-14 · LOW — Ambiguous Partial Match in `close_window()`
- **File:** [gui.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/tools/gui.py)
- **Fix:** Rejected 1-character titles and ambiguous partial matches (>1 matching window with no exact match).
- **Retest:** `SEC-H03` **PASS**.

### VULN-15 · LOW — Log Rotation, Shortcut Escaping & Doctor Redaction
- **Files:** [telemetry.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/telemetry.py), [startup.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/startup.py), [doctor.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/doctor.py)
- **Fix:** Stripped free-text `query` fields from `anu_metrics.log` and added `2 MB` rotation; added `_ps_quote()` single-quote escaping in `create_desktop_shortcut()`; fixed `doctor.py` model lookup and added `redact_secrets()` on error output.
- **Retest:** `SEC-B07` & `SEC-H04` **PASS**.

### VULN-16 · LOW — Temp File Cleanup in `write_text_file()`
- **File:** [files.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/tools/files.py)
- **Fix:** Wrapped write/replace in `try/except` to unlink `.skydive-tmp` on failure.
- **Retest:** `SEC-F02` **PASS**.
