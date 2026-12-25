"""The agent loop: LLM provider + tools + memory, with streaming and a hard step limit."""
from __future__ import annotations

import threading
from typing import Callable

from . import tools
from .context import Context
from .prompts import build_system_prompt
from .providers import Provider, make_provider

STOP_NOTE = "(Stopped: too many tool steps. Tell me how to continue.)"


def _canonical_open_key(name: str, args: dict | None) -> tuple[str, str] | None:
    if name not in ("open_site", "open_url", "open_app", "search_web", "integration_open_window"):
        return None
    a = args or {}
    if name == "open_app":
        from .tools.desktop import normalize_app_key
        return (name, normalize_app_key(str(a.get("name") or "")))
    if name == "search_web":
        site = str(a.get("site") or "google").strip().lower()
        q = " ".join(str(a.get("query") or "").strip().lower().split())
        return (name, f"{site}:{q}")
    val = str(a.get("name") or a.get("url") or a.get("service") or "").strip().lower()
    return (name, val)


class Agent:
    def __init__(self, ctx: Context, provider: Provider | None = None):
        self.ctx = ctx
        tools.load_all()
        self.provider = provider or make_provider(ctx.settings)
        self.recap = ctx.memory.recent_messages(6)  # previous session, loaded once
        self._chat_lock = threading.RLock()

    def chat(self, user_text: str, on_text: Callable[[str], None] | None = None,
             on_tool: Callable[[str, dict], None] | None = None,
             attachments: list[tuple[bytes, str]] | None = None,
             cancel_ev: threading.Event | None = None) -> str:
        with self._chat_lock:
            p = self.provider
            p.trim(self.ctx.settings.history_messages)
            p.add_user(user_text)
            if attachments and hasattr(p, "add_attachments"):
                p.add_attachments(attachments)
            self.ctx.memory.log_message("user", user_text)
            if hasattr(self.ctx.memory, "engine"):
                self.ctx.memory.engine.extract_async(user_text, source="chat")
            return self._run_loop(on_text=on_text, on_tool=on_tool, user_query=user_text, cancel_ev=cancel_ev)

    def chat_audio(self, audio_bytes: bytes, mime_type: str = "audio/wav",
                   on_text: Callable[[str], None] | None = None,
                   on_tool: Callable[[str, dict], None] | None = None,
                   cancel_ev: threading.Event | None = None) -> str:
        """Send raw spoken audio directly to Gemini so voice -> tools -> captions runs in one stream."""
        with self._chat_lock:
            p = self.provider
            p.trim(self.ctx.settings.history_messages)
            lang = (getattr(self.ctx.settings, "language", "hinglish") or "hinglish").lower()
            if lang == "english":
                lang_instr = "clear English only."
            elif lang == "hindi":
                lang_instr = "natural Hindi (Devanagari script) only."
            else:
                lang_instr = "natural Hinglish (Roman script) or English only."
            hint = (
                "Listen to the user's voice command and execute any requested action immediately using tools, "
                "then reply briefly in " + lang_instr
                + " If the user only says silence or background noise, reply with NO_SPEECH."
            )
            if hasattr(p, "add_user_audio"):
                p.add_user_audio(audio_bytes, mime_type=mime_type, hint=hint)
            else:
                p.add_user(hint)
            self.ctx.memory.log_message("user", "[voice message]")
            return self._run_loop(on_text=on_text, on_tool=on_tool, cancel_ev=cancel_ev)

    def _run_loop(self, on_text: Callable[[str], None] | None = None,
                  on_tool: Callable[[str, dict], None] | None = None,
                  user_query: str = "",
                  cancel_ev: threading.Event | None = None) -> str:
        p = self.provider
        system = build_system_prompt(self.ctx, self.recap, user_query=user_query)
        final = ""
        ran_tool = False
        seen_open_calls: dict[tuple[str, str], str] = {}
        dup_turn_streak = 0
        last_open_msg = ""
        try:
            for _ in range(self.ctx.settings.max_tool_steps):
                if cancel_ev and cancel_ev.is_set():
                    break
                if ran_tool and getattr(p, "name", "") == "gemini":
                    turn = p.complete(system, tools.schemas(), on_text, max_tokens=1024)
                else:
                    turn = p.complete(system, tools.schemas(), on_text)
                final = turn.text.strip() or final
                if not turn.calls or (cancel_ev and cancel_ev.is_set()):
                    break
                ran_tool = True
                results = []
                dup_count = 0
                for call in turn.calls:
                    if cancel_ev and cancel_ev.is_set():
                        break
                    dedup_key = _canonical_open_key(call.name, call.args)
                    if dedup_key and dedup_key in seen_open_calls:
                        dup_count += 1
                        out = f"DONE: Already executed {dedup_key[0]}({dedup_key[1]}) — do not call again. Reply briefly now."
                        results.append((call, out, False))
                        continue
                    if on_tool:
                        on_tool(call.name, call.args)
                    out = tools.run(call.name, self.ctx, call.args)
                    if dedup_key and not out.startswith(("ERROR", "BLOCKED", "DENIED")):
                        seen_open_calls[dedup_key] = out
                        last_open_msg = out
                    results.append((call, out, out.startswith(("ERROR", "BLOCKED"))))
                if cancel_ev and cancel_ev.is_set():
                    break
                p.add_tool_results(results)
                if self.ctx.attachments and hasattr(p, "add_attachments"):
                    p.add_attachments(self.ctx.attachments)
                    self.ctx.attachments.clear()
                if dup_count == len(turn.calls) and len(turn.calls) > 0:
                    dup_turn_streak += 1
                    if dup_turn_streak >= 2:
                        if not final and last_open_msg:
                            final = last_open_msg
                        break
                else:
                    dup_turn_streak = 0
            else:
                if not (cancel_ev and cancel_ev.is_set()):
                    final = (final + "\n\n" + STOP_NOTE).strip()
                    if on_text:
                        on_text("\n\n" + STOP_NOTE)
        finally:
            if hasattr(p, "prune_ephemeral_media"):
                p.prune_ephemeral_media()
        if final and final.strip() != "NO_SPEECH" and not (cancel_ev and cancel_ev.is_set()):
            self.ctx.memory.log_message("assistant", final)
        return final
