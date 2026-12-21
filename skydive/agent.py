"""The agent loop: LLM provider + tools + memory, with streaming and a hard step limit."""
from __future__ import annotations

import threading
from typing import Callable

from . import tools
from .context import Context
from .prompts import build_system_prompt
from .providers import Provider, make_provider

STOP_NOTE = "(Stopped: too many tool steps. Tell me how to continue.)"


class Agent:
    def __init__(self, ctx: Context, provider: Provider | None = None):
        self.ctx = ctx
        tools.load_all()
        self.provider = provider or make_provider(ctx.settings)
        self.recap = ctx.memory.recent_messages(6)  # previous session, loaded once
        self._chat_lock = threading.RLock()

    def chat(self, user_text: str, on_text: Callable[[str], None] | None = None,
             on_tool: Callable[[str, dict], None] | None = None) -> str:
        with self._chat_lock:
            p = self.provider
            p.trim(self.ctx.settings.history_messages)
            p.add_user(user_text)
            self.ctx.memory.log_message("user", user_text)
            if hasattr(self.ctx.memory, "engine"):
                self.ctx.memory.engine.extract_async(user_text, source="chat")
            return self._run_loop(on_text=on_text, on_tool=on_tool, user_query=user_text)

    def chat_audio(self, audio_bytes: bytes, mime_type: str = "audio/wav",
                   on_text: Callable[[str], None] | None = None,
                   on_tool: Callable[[str, dict], None] | None = None) -> str:
        """Send raw spoken audio directly to Gemini so voice -> tools -> voice runs in one stream."""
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
            return self._run_loop(on_text=on_text, on_tool=on_tool)

    def _run_loop(self, on_text: Callable[[str], None] | None = None,
                  on_tool: Callable[[str, dict], None] | None = None,
                  user_query: str = "") -> str:
        p = self.provider
        system = build_system_prompt(self.ctx, self.recap, user_query=user_query)
        final = ""
        ran_tool = False
        for _ in range(self.ctx.settings.max_tool_steps):
            if ran_tool and getattr(p, "name", "") == "gemini":
                turn = p.complete(system, tools.schemas(), on_text, max_tokens=160)
            else:
                turn = p.complete(system, tools.schemas(), on_text)
            final = turn.text.strip() or final
            if not turn.calls:
                break
            ran_tool = True
            results = []
            for call in turn.calls:
                if on_tool:
                    on_tool(call.name, call.args)
                out = tools.run(call.name, self.ctx, call.args)
                results.append((call, out, out.startswith(("ERROR", "BLOCKED"))))
            p.add_tool_results(results)
            if self.ctx.attachments and hasattr(p, "add_attachments"):
                p.add_attachments(self.ctx.attachments)
                self.ctx.attachments.clear()
        else:
            final = (final + "\n\n" + STOP_NOTE).strip()
            if on_text:
                on_text("\n\n" + STOP_NOTE)
        if final and final.strip() != "NO_SPEECH":
            self.ctx.memory.log_message("assistant", final)
        return final
