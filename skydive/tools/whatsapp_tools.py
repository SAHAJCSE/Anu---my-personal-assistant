"""LLM tools for WhatsApp automation (with Gate approval for sending & calling)."""
from __future__ import annotations

import json

from ..whatsapp_skill import WhatsAppSkill
from . import tool

_WA = WhatsAppSkill()


@tool(
    "whatsapp_search",
    "Search WhatsApp chats or messages for a contact or keyword.",
    {"query": {"type": "string", "description": "Contact name or search keyword (e.g. 'Mom' or 'PDF')."}},
    ["query"],
)
def whatsapp_search(ctx, query: str) -> str:
    share = bool(getattr(ctx.settings, "share_button_names", True))
    return json.dumps(_WA.search_chats(query, share_names=share))


@tool(
    "whatsapp_open_chat",
    "Open a specific contact's WhatsApp chat with disambiguation and verification.",
    {"contact": {"type": "string", "description": "Contact or group name to open."}},
    ["contact"],
)
def whatsapp_open_chat(ctx, contact: str) -> str:
    share = bool(getattr(ctx.settings, "share_button_names", True))
    return json.dumps(_WA.open_chat(contact, share_names=share))


@tool(
    "whatsapp_send_message",
    "Send a WhatsApp message to a contact after explicit user confirmation.",
    {
        "contact": {"type": "string", "description": "Recipient contact name."},
        "message": {"type": "string", "description": "Exact message text to send."},
    },
    ["contact", "message"],
)
def whatsapp_send_message(ctx, contact: str, message: str) -> str:
    if not ctx.gate.confirm(f"Send WhatsApp message to {contact}: \"{message}\""):
        return "DENIED: User cancelled WhatsApp message."
    share = bool(getattr(ctx.settings, "share_button_names", True))
    return json.dumps(_WA.send_message(contact, message, approved=True, share_names=share))


@tool(
    "whatsapp_call",
    "Start a WhatsApp voice or video call with a contact after explicit user confirmation.",
    {
        "contact": {"type": "string", "description": "Contact name to call."},
        "video": {"type": "boolean", "description": "True for video call, False for voice call."},
    },
    ["contact"],
)
def whatsapp_call(ctx, contact: str, video: bool = False) -> str:
    kind = "video call" if video else "voice call"
    if not ctx.gate.confirm(f"Start WhatsApp {kind} with {contact}?"):
        return f"DENIED: User cancelled WhatsApp {kind}."
    share = bool(getattr(ctx.settings, "share_button_names", True))
    return json.dumps(_WA.start_call(contact, video=bool(video), approved=True, share_names=share))
