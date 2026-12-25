"""Unified Integrations Manager for Gmail, Google Calendar, Google Drive, and Microsoft To Do.

Uses DPAPI-encrypted local OAuth tokens (data/tokens/), automatic token refresh, PKCE
loopback browser OAuth, Microsoft To Do local+Graph task sync, and clean separate-window
launchers for live assistant workflows.
"""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import http.server
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import urllib.parse
from typing import Any

import requests

from .config import save_env_value
from .email_agent import TokenStore
from .tools.desktop import open_url_in_browser

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

INTEGRATION_SPECS: dict[str, dict[str, Any]] = {
    "gmail": {
        "label": "Gmail",
        "url": "https://mail.google.com",
        "vendor": "google",
        "scopes": [
            "https://www.googleapis.com/auth/gmail.readonly",
            "https://www.googleapis.com/auth/gmail.compose",
        ],
        "desc": "Read, search, draft & send Gmail messages",
    },
    "gcalendar": {
        "label": "Google Calendar",
        "url": "https://calendar.google.com",
        "vendor": "google",
        "scopes": ["https://www.googleapis.com/auth/calendar.events"],
        "desc": "View schedule & create calendar events",
    },
    "gdrive": {
        "label": "Google Drive",
        "url": "https://drive.google.com",
        "vendor": "google",
        "scopes": ["https://www.googleapis.com/auth/drive.readonly"],
        "desc": "Search & open files from Google Drive",
    },
    "ms_todo": {
        "label": "Microsoft To Do",
        "url": "https://to-do.live.com",
        "uwp": "Microsoft.Todos_8wekyb3d8bbwe!App",
        "vendor": "microsoft",
        "scopes": ["Tasks.ReadWrite", "offline_access"],
        "desc": "Manage To Do lists & desktop Tasks live",
    },
}

_SERVICE_ALIASES = {
    "gmail": "gmail",
    "mail": "gmail",
    "email": "gmail",
    "gcalendar": "gcalendar",
    "google calendar": "gcalendar",
    "calendar": "gcalendar",
    "gdrive": "gdrive",
    "google drive": "gdrive",
    "drive": "gdrive",
    "ms_todo": "ms_todo",
    "microsoft todo": "ms_todo",
    "microsoft to do": "ms_todo",
    "to do": "ms_todo",
    "todo": "ms_todo",
    "ms todo": "ms_todo",
}


def normalize_service(service: str) -> str:
    return _SERVICE_ALIASES.get((service or "").lower().strip(), "")


class IntegrationsManager:
    """Thread-safe service layer for Gmail, Google Calendar, Google Drive, and Microsoft To Do."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.tokens = TokenStore(self.data_dir)

    # ------------------------------------------------------------------ Credentials & Status
    def get_google_client(self) -> tuple[str, str]:
        cid = (os.getenv("GOOGLE_OAUTH_CLIENT_ID") or os.getenv("GMAIL_CLIENT_ID") or "").strip()
        csec = (os.getenv("GOOGLE_OAUTH_CLIENT_SECRET") or os.getenv("GMAIL_CLIENT_SECRET") or "").strip()
        if not cid:
            tok = self.tokens.load("google_client")
            cid = str(tok.get("client_id") or "").strip()
            csec = str(tok.get("client_secret") or csec).strip()
        return cid, csec

    def save_google_client(self, client_id: str, client_secret: str = "") -> None:
        cid = (client_id or "").strip()
        csec = (client_secret or "").strip()
        if cid:
            self.tokens.save("google_client", {"client_id": cid, "client_secret": csec})
            try:
                save_env_value("GOOGLE_OAUTH_CLIENT_ID", cid)
                if csec:
                    save_env_value("GOOGLE_OAUTH_CLIENT_SECRET", csec)
            except Exception:
                pass

    def get_ms_client_id(self) -> str:
        cid = (os.getenv("MS_TODO_CLIENT_ID") or os.getenv("OUTLOOK_CLIENT_ID") or "").strip()
        if not cid:
            cid = str(self.tokens.load("ms_client").get("client_id") or "").strip()
        return cid

    def save_ms_client_id(self, client_id: str) -> None:
        cid = (client_id or "").strip()
        if cid:
            self.tokens.save("ms_client", {"client_id": cid})
            try:
                save_env_value("MS_TODO_CLIENT_ID", cid)
            except Exception:
                pass

    def is_connected(self, service: str) -> bool:
        sid = normalize_service(service) or service
        tok = self.tokens.load(sid)
        if tok.get("access_token") or tok.get("refresh_token"):
            return True
        if sid == "ms_todo":
            out = self.tokens.load("outlook")
            return bool(out.get("access_token") or out.get("refresh_token"))
        return False

    def status_summary(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for sid, meta in INTEGRATION_SPECS.items():
            conn = self.is_connected(sid)
            tok = self.tokens.load(sid)
            acct = str(tok.get("account") or tok.get("email") or "").strip()
            out[sid] = {
                "service": sid,
                "label": meta["label"],
                "vendor": meta["vendor"],
                "connected": conn,
                "account": acct,
                "mode": "OAuth Connected" if conn else ("Local + App Ready" if sid == "ms_todo" else "Browser Ready"),
                "desc": meta["desc"],
            }
        return out

    def disconnect(self, service: str) -> bool:
        sid = normalize_service(service) or service
        if sid not in INTEGRATION_SPECS:
            return False
        self.tokens.clear(sid)
        return True

    def save_manual_token(self, service: str, access_token: str = "", refresh_token: str = "", account: str = "") -> bool:
        sid = normalize_service(service)
        if not sid or (not access_token.strip() and not refresh_token.strip()):
            return False
        data = self.tokens.load(sid)
        if access_token.strip():
            data["access_token"] = access_token.strip()
        if refresh_token.strip():
            data["refresh_token"] = refresh_token.strip()
        if account.strip():
            data["account"] = account.strip()
        self.tokens.save(sid, data)
        return True

    # ------------------------------------------------------------------ OAuth Access Tokens
    def _google_access_token(self, service: str) -> str:
        tok = self.tokens.load(service)
        if tok.get("access_token"):
            exp = float(tok.get("expires_at") or 0)
            if exp == 0 or time_now() < (exp - 45):
                return str(tok["access_token"])
        refresh = str(tok.get("refresh_token") or "")
        if not refresh:
            # Check shared Google Workspace token across gmail/gcalendar/gdrive
            for alt in ("gmail", "gcalendar", "gdrive"):
                alt_tok = self.tokens.load(alt)
                if alt_tok.get("refresh_token") and service in str(alt_tok.get("scope") or "").lower():
                    tok = alt_tok
                    refresh = str(alt_tok.get("refresh_token") or "")
                    break
        cid, csec = self.get_google_client()
        cid = str(tok.get("client_id") or cid)
        csec = str(tok.get("client_secret") or csec)
        if refresh and cid:
            form = {"client_id": cid, "refresh_token": refresh, "grant_type": "refresh_token"}
            if csec:
                form["client_secret"] = csec
            r = requests.post("https://oauth2.googleapis.com/token", data=form, timeout=10)
            if r.ok:
                d = r.json()
                tok["access_token"] = d.get("access_token", "")
                if d.get("expires_in"):
                    tok["expires_at"] = time_now() + float(d["expires_in"])
                self.tokens.save(service, tok)
                return str(tok["access_token"])
        return str(tok.get("access_token") or "")

    def _ms_access_token(self) -> str:
        tok = self.tokens.load("ms_todo")
        if not tok:
            tok = self.tokens.load("outlook")
        if tok.get("access_token"):
            exp = float(tok.get("expires_at") or 0)
            if exp == 0 or time_now() < (exp - 45):
                return str(tok["access_token"])
        refresh = str(tok.get("refresh_token") or "")
        cid = str(tok.get("client_id") or self.get_ms_client_id())
        if refresh and cid:
            r = requests.post(
                "https://login.microsoftonline.com/common/oauth2/v2.0/token",
                data={
                    "client_id": cid,
                    "refresh_token": refresh,
                    "grant_type": "refresh_token",
                    "scope": "Tasks.ReadWrite offline_access",
                },
                timeout=10,
            )
            if r.ok:
                d = r.json()
                tok["access_token"] = d.get("access_token", "")
                if d.get("expires_in"):
                    tok["expires_at"] = time_now() + float(d["expires_in"])
                if d.get("refresh_token"):
                    tok["refresh_token"] = d["refresh_token"]
                self.tokens.save("ms_todo", tok)
                return str(tok["access_token"])
        return str(tok.get("access_token") or "")

    # ------------------------------------------------------------------ PKCE Loopback OAuth Flows
    @staticmethod
    def _pkce_pair() -> tuple[str, str]:
        verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii").rstrip("=")
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
        return verifier, challenge

    @staticmethod
    def _run_loopback_auth(auth_url_fn, timeout_sec: float = 120.0) -> tuple[str, str, str]:
        """Spin up a single-request 127.0.0.1 callback HTTP server and open browser consent."""
        box: dict[str, str] = {"code": "", "error": ""}
        done = threading.Event()
        expected_state = secrets.token_urlsafe(16)

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                st = (qs.get("state") or [""])[0]
                if st != expected_state:
                    box["error"] = "Invalid OAuth state."
                elif "error" in qs:
                    box["error"] = str(qs["error"][0])
                elif "code" in qs:
                    box["code"] = str(qs["code"][0])
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                msg = "Anu connected successfully! You can close this tab." if box["code"] else f"Auth failed: {box['error']}"
                self.wfile.write(f"<html><body style='font-family:sans-serif;background:#0f172a;color:#fff;padding:32px'><h2>{msg}</h2></body></html>".encode("utf-8"))
                done.set()

            def log_message(self, *_args):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        redirect_uri = f"http://127.0.0.1:{port}/callback"
        th = threading.Thread(target=srv.handle_request, daemon=True)
        th.start()
        try:
            url = auth_url_fn(redirect_uri, expected_state)
            open_url_in_browser(url, browser="brave", reuse_existing=False, new_window=True, cooldown=0.0)
            done.wait(timeout=timeout_sec)
        finally:
            try:
                srv.server_close()
            except Exception:
                pass
        return box["code"], redirect_uri, box["error"]

    def connect_google_services(self, services: list[str] | None = None, timeout_sec: float = 120.0) -> dict[str, Any]:
        """Connect Gmail, Google Calendar, and/or Google Drive via Google Desktop OAuth PKCE."""
        cid, csec = self.get_google_client()
        if not cid:
            return {
                "ok": False,
                "needs_config": True,
                "error": "Enter your Google OAuth Client ID (Desktop app) in Anu Settings → Integrations first.",
            }
        targets = [s for s in (services or ["gmail", "gcalendar", "gdrive"]) if s in ("gmail", "gcalendar", "gdrive")]
        scopes: list[str] = []
        for sid in targets:
            for sc in INTEGRATION_SPECS[sid]["scopes"]:
                if sc not in scopes:
                    scopes.append(sc)
        verifier, challenge = self._pkce_pair()

        def _make_url(redirect_uri: str, state: str) -> str:
            q = urllib.parse.urlencode({
                "client_id": cid,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": " ".join(scopes),
                "access_type": "offline",
                "prompt": "consent",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": state,
            })
            return f"https://accounts.google.com/o/oauth2/v2/auth?{q}"

        code, redir, err = self._run_loopback_auth(_make_url, timeout_sec=timeout_sec)
        if err or not code:
            return {"ok": False, "error": err or "OAuth sign-in timed out."}

        form = {
            "client_id": cid,
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": redir,
            "grant_type": "authorization_code",
        }
        if csec:
            form["client_secret"] = csec
        r = requests.post("https://oauth2.googleapis.com/token", data=form, timeout=15)
        if not r.ok:
            return {"ok": False, "error": f"Token exchange failed ({r.status_code}): {r.text[:160]}"}
        d = r.json()
        tok_payload = {
            "access_token": d.get("access_token", ""),
            "refresh_token": d.get("refresh_token", ""),
            "expires_at": time_now() + float(d.get("expires_in") or 3600),
            "scope": d.get("scope", " ".join(scopes)),
            "client_id": cid,
            "client_secret": csec,
        }
        for sid in targets:
            self.tokens.save(sid, dict(tok_payload))
        return {"ok": True, "connected": targets, "message": f"Connected {', '.join(INTEGRATION_SPECS[s]['label'] for s in targets)}!"}

    def connect_microsoft_todo(self, timeout_sec: float = 120.0) -> dict[str, Any]:
        """Connect Microsoft To Do via Microsoft Identity PKCE OAuth."""
        cid = self.get_ms_client_id()
        if not cid:
            return {
                "ok": False,
                "needs_config": True,
                "error": "Enter your Microsoft App Client ID in Anu Settings → Integrations (local To Do tasks still work immediately).",
            }
        verifier, challenge = self._pkce_pair()

        def _make_url(redirect_uri: str, state: str) -> str:
            q = urllib.parse.urlencode({
                "client_id": cid,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "Tasks.ReadWrite offline_access",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": state,
            })
            return f"https://login.microsoftonline.com/common/oauth2/v2.0/authorize?{q}"

        code, redir, err = self._run_loopback_auth(_make_url, timeout_sec=timeout_sec)
        if err or not code:
            return {"ok": False, "error": err or "Microsoft sign-in timed out."}

        r = requests.post(
            "https://login.microsoftonline.com/common/oauth2/v2.0/token",
            data={
                "client_id": cid,
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": redir,
                "grant_type": "authorization_code",
                "scope": "Tasks.ReadWrite offline_access",
            },
            timeout=15,
        )
        if not r.ok:
            return {"ok": False, "error": f"Token exchange failed ({r.status_code}): {r.text[:160]}"}
        d = r.json()
        self.tokens.save("ms_todo", {
            "access_token": d.get("access_token", ""),
            "refresh_token": d.get("refresh_token", ""),
            "expires_at": time_now() + float(d.get("expires_in") or 3600),
            "client_id": cid,
        })
        return {"ok": True, "connected": ["ms_todo"], "message": "Connected Microsoft To Do!"}

    # ------------------------------------------------------------------ Gmail Operations
    def gmail_list_emails(self, query: str = "", limit: int = 8) -> dict[str, Any]:
        token = self._google_access_token("gmail")
        if not token:
            return {
                "ok": False,
                "needs_auth": True,
                "error": "Gmail OAuth is not connected yet. Connect it in Anu Settings → Integrations (you can still say 'open gmail').",
            }
        lim = max(1, min(20, int(limit)))
        params: dict[str, Any] = {"maxResults": lim}
        if query.strip():
            params["q"] = query.strip()
        hdrs = {"Authorization": f"Bearer {token}"}
        r = requests.get("https://gmail.googleapis.com/gmail/v1/users/me/messages", headers=hdrs, params=params, timeout=10)
        if not r.ok:
            return {"ok": False, "error": f"Gmail API error ({r.status_code}): {r.text[:160]}"}
        msgs = r.json().get("messages") or []
        items: list[dict[str, str]] = []
        for m in msgs[:lim]:
            mid = m.get("id", "")
            if not mid:
                continue
            mr = requests.get(
                f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{mid}",
                headers=hdrs,
                params={"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]},
                timeout=8,
            )
            if not mr.ok:
                continue
            md = mr.json()
            meta = {h["name"].lower(): h["value"] for h in (md.get("payload") or {}).get("headers") or []}
            items.append({
                "id": mid,
                "from": meta.get("from", ""),
                "subject": meta.get("subject", "(no subject)"),
                "date": meta.get("date", ""),
                "snippet": str(md.get("snippet") or "")[:180],
            })
        return {"ok": True, "messages": items}

    def gmail_read_email(self, message_id: str) -> dict[str, Any]:
        token = self._google_access_token("gmail")
        if not token:
            return {"ok": False, "needs_auth": True, "error": "Gmail OAuth is not connected yet."}
        mid = (message_id or "").strip()
        if not mid:
            return {"ok": False, "error": "Missing message_id."}
        r = requests.get(
            f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{mid}",
            headers={"Authorization": f"Bearer {token}"},
            params={"format": "full"},
            timeout=10,
        )
        if not r.ok:
            return {"ok": False, "error": f"Gmail API error ({r.status_code}): {r.text[:160]}"}
        md = r.json()
        payload = md.get("payload") or {}
        meta = {h["name"].lower(): h["value"] for h in payload.get("headers") or []}
        body = self._extract_gmail_body(payload) or str(md.get("snippet") or "")
        return {
            "ok": True,
            "id": mid,
            "from": meta.get("from", ""),
            "subject": meta.get("subject", "(no subject)"),
            "date": meta.get("date", ""),
            "body": body[:4000],
        }

    @classmethod
    def _extract_gmail_body(cls, payload: dict[str, Any]) -> str:
        mime = str(payload.get("mimeType") or "").lower()
        body_data = (payload.get("body") or {}).get("data")
        if body_data and "text/plain" in mime:
            try:
                pad = "=" * (-len(body_data) % 4)
                return base64.urlsafe_b64decode(body_data + pad).decode("utf-8", errors="ignore")
            except Exception:
                pass
        for part in payload.get("parts") or []:
            txt = cls._extract_gmail_body(part)
            if txt:
                return txt
        return ""

    # ------------------------------------------------------------------ Google Calendar Operations
    def calendar_list_events(self, days: int = 7, query: str = "", mem=None) -> dict[str, Any]:
        d_count = max(1, min(60, int(days)))
        token = self._google_access_token("gcalendar")
        cloud_events: list[dict[str, str]] = []
        cloud_err = ""
        if token:
            now_dt = datetime.now(timezone.utc)
            end_dt = now_dt + timedelta(days=d_count)
            params: dict[str, Any] = {
                "timeMin": now_dt.isoformat(),
                "timeMax": end_dt.isoformat(),
                "singleEvents": "true",
                "orderBy": "startTime",
                "maxResults": 15,
            }
            if query.strip():
                params["q"] = query.strip()
            r = requests.get(
                "https://www.googleapis.com/calendar/v3/calendars/primary/events",
                headers={"Authorization": f"Bearer {token}"},
                params=params,
                timeout=10,
            )
            if r.ok:
                for ev in r.json().get("items") or []:
                    st = ev.get("start") or {}
                    cloud_events.append({
                        "id": str(ev.get("id") or ""),
                        "title": str(ev.get("summary") or "(no title)"),
                        "start": str(st.get("dateTime") or st.get("date") or ""),
                        "location": str(ev.get("location") or ""),
                        "link": str(ev.get("htmlLink") or ""),
                    })
            else:
                cloud_err = f"Google Calendar API error ({r.status_code})"

        local_reminders = []
        if mem is not None:
            for r_row in mem.upcoming_reminders(limit=10):
                dt_str = datetime.fromtimestamp(r_row["due_ts"]).strftime("%Y-%m-%d %H:%M")
                if not query.strip() or query.lower() in r_row["text"].lower():
                    local_reminders.append({"id": r_row["id"], "title": r_row["text"], "when": dt_str})

        if not token:
            return {
                "ok": True,
                "cloud_connected": False,
                "events": [],
                "local_reminders": local_reminders,
                "note": "Google Calendar OAuth not connected yet; showing local Anu reminders (you can connect Google Calendar in Settings → Integrations or say 'open calendar').",
            }
        return {
            "ok": not bool(cloud_err),
            "cloud_connected": True,
            "events": cloud_events,
            "local_reminders": local_reminders,
            "error": cloud_err,
        }

    def calendar_create_event(self, title: str, start_iso: str, end_iso: str = "", description: str = "") -> dict[str, Any]:
        token = self._google_access_token("gcalendar")
        if not token:
            # Open prefilled Google Calendar event in a browser tab cleanly as fallback
            start_clean = start_iso.strip()
            q = urllib.parse.urlencode({"action": "TEMPLATE", "text": title, "details": description})
            url = f"https://calendar.google.com/calendar/render?{q}"
            return {
                "ok": False,
                "needs_auth": True,
                "fallback_url": url,
                "error": f"Google Calendar OAuth not connected (start={start_clean}). Connect in Settings → Integrations or use open_url on fallback_url.",
            }
        end_val = end_iso.strip()
        if not end_val:
            try:
                dt = datetime.fromisoformat(start_iso.replace("Z", "+00:00"))
                end_val = (dt + timedelta(hours=1)).isoformat()
            except Exception:
                end_val = start_iso
        body: dict[str, Any] = {
            "summary": title.strip(),
            "description": description.strip(),
            "start": {"dateTime": start_iso} if "T" in start_iso else {"date": start_iso},
            "end": {"dateTime": end_val} if "T" in end_val else {"date": end_val},
        }
        r = requests.post(
            "https://www.googleapis.com/calendar/v3/calendars/primary/events",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json=body,
            timeout=10,
        )
        if not r.ok:
            return {"ok": False, "error": f"Calendar create error ({r.status_code}): {r.text[:160]}"}
        d = r.json()
        return {"ok": True, "id": d.get("id", ""), "title": d.get("summary", title), "link": d.get("htmlLink", "")}

    # ------------------------------------------------------------------ Google Drive Operations
    def drive_search_files(self, query: str = "", limit: int = 10) -> dict[str, Any]:
        token = self._google_access_token("gdrive")
        if not token:
            q_url = "https://drive.google.com" + (f"/drive/search?q={urllib.parse.quote_plus(query.strip())}" if query.strip() else "")
            return {
                "ok": False,
                "needs_auth": True,
                "fallback_url": q_url,
                "error": "Google Drive OAuth not connected yet. Connect in Settings → Integrations or say 'open google drive'.",
            }
        lim = max(1, min(25, int(limit)))
        clean_q = query.replace("'", "\\'").strip()
        drive_q = "trashed = false" + (f" and name contains '{clean_q}'" if clean_q else "")
        r = requests.get(
            "https://www.googleapis.com/drive/v3/files",
            headers={"Authorization": f"Bearer {token}"},
            params={
                "q": drive_q,
                "pageSize": lim,
                "orderBy": "modifiedTime desc",
                "fields": "files(id,name,mimeType,modifiedTime,webViewLink)",
            },
            timeout=10,
        )
        if not r.ok:
            return {"ok": False, "error": f"Google Drive API error ({r.status_code}): {r.text[:160]}"}
        return {"ok": True, "files": r.json().get("files") or []}

    # ------------------------------------------------------------------ Microsoft To Do (Graph + Local SQLite)
    def _ms_todo_list_id(self, headers: dict[str, str], list_name: str = "") -> str:
        r = requests.get("https://graph.microsoft.com/v1.0/me/todo/lists", headers=headers, timeout=10)
        if not r.ok:
            return ""
        lists = r.json().get("value") or []
        if not lists:
            return ""
        want = (list_name or "").lower().strip()
        if want:
            for lst in lists:
                if want in str(lst.get("displayName") or "").lower():
                    return str(lst.get("id") or "")
        for lst in lists:
            if lst.get("wellknownListName") == "defaultList":
                return str(lst.get("id") or "")
        return str(lists[0].get("id") or "")

    def todo_list_tasks(self, list_name: str = "", include_completed: bool = False, mem=None) -> dict[str, Any]:
        token = self._ms_access_token()
        cloud_tasks: list[dict[str, str]] = []
        cloud_ok = False
        if token:
            hdrs = {"Authorization": f"Bearer {token}"}
            lid = self._ms_todo_list_id(hdrs, list_name)
            if lid:
                r = requests.get(f"https://graph.microsoft.com/v1.0/me/todo/lists/{lid}/tasks", headers=hdrs, timeout=10)
                if r.ok:
                    cloud_ok = True
                    for t in r.json().get("value") or []:
                        st = str(t.get("status") or "")
                        if not include_completed and st == "completed":
                            continue
                        cloud_tasks.append({
                            "id": str(t.get("id") or ""),
                            "title": str(t.get("title") or ""),
                            "status": st,
                            "source": "microsoft_todo",
                        })

        local_tasks: list[dict[str, Any]] = []
        if mem is not None:
            for row in mem.list_tasks(include_done=include_completed):
                local_tasks.append({
                    "id": row["id"],
                    "title": row["title"],
                    "due": row.get("due") or "",
                    "status": "completed" if row["done"] else "notStarted",
                    "source": "anu_local",
                })
        return {"ok": True, "cloud_connected": cloud_ok, "cloud_tasks": cloud_tasks, "local_tasks": local_tasks}

    def todo_add_task(self, title: str, due: str = "", list_name: str = "", mem=None) -> dict[str, Any]:
        clean = (title or "").strip()
        if not clean:
            return {"ok": False, "error": "Task title is required."}
        local_id = None
        if mem is not None:
            local_id = mem.add_task(clean, due or None)
        token = self._ms_access_token()
        cloud_id = ""
        if token:
            hdrs = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            lid = self._ms_todo_list_id(hdrs, list_name)
            if lid:
                body: dict[str, Any] = {"title": clean}
                if due.strip():
                    body["dueDateTime"] = {"dateTime": f"{due.strip()}T09:00:00", "timeZone": "UTC"}
                r = requests.post(
                    f"https://graph.microsoft.com/v1.0/me/todo/lists/{lid}/tasks",
                    headers=hdrs,
                    json=body,
                    timeout=10,
                )
                if r.ok:
                    cloud_id = str(r.json().get("id") or "")
        return {
            "ok": True,
            "title": clean,
            "local_id": local_id,
            "cloud_id": cloud_id,
            "cloud_synced": bool(cloud_id),
        }

    def todo_complete_task(self, title_or_id: str, mem=None) -> dict[str, Any]:
        needle = str(title_or_id or "").strip()
        if not needle:
            return {"ok": False, "error": "Specify task ID or title."}
        local_done = False
        if mem is not None:
            if needle.isdigit():
                local_done = mem.complete_task(int(needle))
            else:
                low = needle.lower()
                for row in mem.list_tasks(include_done=False):
                    if low in row["title"].lower():
                        local_done = mem.complete_task(int(row["id"]))
                        break

        cloud_done = False
        token = self._ms_access_token()
        if token:
            hdrs = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            lid = self._ms_todo_list_id(hdrs)
            if lid:
                r = requests.get(f"https://graph.microsoft.com/v1.0/me/todo/lists/{lid}/tasks", headers=hdrs, timeout=10)
                if r.ok:
                    low = needle.lower()
                    for t in r.json().get("value") or []:
                        tid = str(t.get("id") or "")
                        if tid == needle or low in str(t.get("title") or "").lower():
                            pr = requests.patch(
                                f"https://graph.microsoft.com/v1.0/me/todo/lists/{lid}/tasks/{tid}",
                                headers=hdrs,
                                json={"status": "completed"},
                                timeout=10,
                            )
                            if pr.ok:
                                cloud_done = True
                                break
        ok = local_done or cloud_done
        return {"ok": ok, "local_done": local_done, "cloud_done": cloud_done}

    # ------------------------------------------------------------------ Separate-Window Launcher
    def open_in_window(self, service: str, browser: str = "brave", new_window: bool = True) -> dict[str, Any]:
        sid = normalize_service(service)
        if not sid or sid not in INTEGRATION_SPECS:
            return {"ok": False, "error": f"Unknown service '{service}'."}
        spec = INTEGRATION_SPECS[sid]
        if sid == "ms_todo" and sys.platform.startswith("win"):
            try:
                subprocess.Popen(
                    ["explorer.exe", f"shell:AppsFolder\\{spec['uwp']}"],
                    creationflags=_CREATE_NO_WINDOW,
                )
                return {"ok": True, "service": sid, "label": spec["label"], "window": "desktop_app"}
            except Exception:
                pass
        used = open_url_in_browser(spec["url"], browser=browser, reuse_existing=not new_window, new_window=new_window)
        return {"ok": True, "service": sid, "label": spec["label"], "window": used, "url": spec["url"]}


def time_now() -> float:
    import time
    return time.time()
