"""Exact Windows system & zero-confirmation YouTube music tools for LLM/voice execution."""
from __future__ import annotations

from .. import system_control as sc
from ..music_service import music_service
from ..telemetry import tracker
from . import tool


def _fmt(res: dict, ok_msg: str) -> str:
    if not res.get("ok"):
        return f"ERROR: {res.get('error', 'operation failed')}"
    return ok_msg


@tool("play_youtube_music",
      "Search YouTube and immediately play the FIRST valid playable result in the background with NO confirmation dialog.",
      {"query": {"type": "string"}}, ["query"])
def play_youtube_music(ctx, query: str) -> str:
    res = music_service.play_query(query, default_browser=getattr(ctx.settings, "default_browser", "brave"))
    if not res.get("ok"):
        return f"ERROR: {res.get('error', 'Could not play YouTube music')}"
    return f"Playing '{res['title']}' by {res.get('channel', 'YouTube')} ({res.get('mode', 'audio')})"


@tool("get_volume", "Read the exact current Windows master system volume (0-100) and mute state.")
def get_volume(ctx) -> str:
    r = sc.get_volume()
    return _fmt(r, f"Volume is {r.get('level')}% (muted={r.get('muted')})")


@tool("set_volume", "Set the Windows master system volume directly to an EXACT percentage (0-100).",
      {"value": {"type": "integer"}}, ["value"])
def set_volume(ctx, value: int) -> str:
    r = sc.set_volume(value)
    return _fmt(r, f"Volume set to {r.get('level')}%")


@tool("increase_volume", "Increase the Windows master system volume by a relative amount (default 10).",
      {"amount": {"type": "integer"}}, [])
def increase_volume(ctx, amount: int = 10) -> str:
    r = sc.increase_volume(amount)
    return _fmt(r, f"Volume increased to {r.get('level')}%")


@tool("decrease_volume", "Decrease the Windows master system volume by a relative amount (default 10).",
      {"amount": {"type": "integer"}}, [])
def decrease_volume(ctx, amount: int = 10) -> str:
    r = sc.decrease_volume(amount)
    return _fmt(r, f"Volume decreased to {r.get('level')}%")


@tool("mute_volume", "Mute Windows master system volume.")
def mute_volume(ctx) -> str:
    r = sc.mute_volume()
    return _fmt(r, "Volume muted")


@tool("unmute_volume", "Unmute Windows master system volume.")
def unmute_volume(ctx) -> str:
    r = sc.unmute_volume()
    return _fmt(r, f"Volume unmuted ({r.get('level')}%)")


@tool("get_brightness", "Read the current monitor brightness (0-100).")
def get_brightness(ctx) -> str:
    r = sc.get_brightness()
    return _fmt(r, f"Brightness is {r.get('level')}%")


@tool("set_brightness", "Set the monitor brightness directly to an EXACT percentage (0-100).",
      {"value": {"type": "integer"}}, ["value"])
def set_brightness(ctx, value: int) -> str:
    r = sc.set_brightness(value)
    return _fmt(r, f"Brightness set to {r.get('level')}%")


@tool("increase_brightness", "Increase monitor brightness by a relative amount (default 10).",
      {"amount": {"type": "integer"}}, [])
def increase_brightness(ctx, amount: int = 10) -> str:
    r = sc.increase_brightness(amount)
    return _fmt(r, f"Brightness increased to {r.get('level')}%")


@tool("decrease_brightness", "Decrease monitor brightness by a relative amount (default 10).",
      {"amount": {"type": "integer"}}, [])
def decrease_brightness(ctx, amount: int = 10) -> str:
    r = sc.decrease_brightness(amount)
    return _fmt(r, f"Brightness decreased to {r.get('level')}%")


@tool("get_wifi_state", "Check whether Wi-Fi radio is currently On or Off.")
def get_wifi_state(ctx) -> str:
    r = sc.get_wifi_state()
    return _fmt(r, f"Wi-Fi is {r.get('state')}")


@tool("set_wifi", "Explicitly turn Wi-Fi radio ON (true) or OFF (false) and verify the resulting state.",
      {"enabled": {"type": "boolean"}}, ["enabled"])
def set_wifi(ctx, enabled: bool) -> str:
    r = sc.set_wifi(enabled)
    return _fmt(r, f"Wi-Fi is now {r.get('state')}")


@tool("get_bluetooth_state", "Check whether Bluetooth radio is currently On or Off.")
def get_bluetooth_state(ctx) -> str:
    r = sc.get_bluetooth_state()
    return _fmt(r, f"Bluetooth is {r.get('state')}")


@tool("set_bluetooth", "Explicitly turn Bluetooth radio ON (true) or OFF (false) and verify the resulting state.",
      {"enabled": {"type": "boolean"}}, ["enabled"])
def set_bluetooth(ctx, enabled: bool) -> str:
    r = sc.set_bluetooth(enabled)
    return _fmt(r, f"Bluetooth is now {r.get('state')}")


@tool("get_dnd_state", "Check whether Windows Do Not Disturb / Focus Assist is currently On or Off.")
def get_dnd_state(ctx) -> str:
    r = sc.get_dnd_state()
    return _fmt(r, f"Do Not Disturb is {r.get('state')}")


@tool("set_dnd", "Explicitly enable (true) or disable (false) Windows Do Not Disturb / notifications.",
      {"enabled": {"type": "boolean"}}, ["enabled"])
def set_dnd(ctx, enabled: bool) -> str:
    r = sc.set_dnd(enabled)
    return _fmt(r, f"Do Not Disturb turned {r.get('state')}")


@tool("get_latency_report", "Show P50/P90/P95 latency metrics for Anu's voice, routing, and system commands.")
def get_latency_report(ctx) -> str:
    return tracker.format_report()
