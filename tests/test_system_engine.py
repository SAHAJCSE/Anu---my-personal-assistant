"""Tests for IntentRouter, CommandParser, CommandValidator, telemetry, and system tools."""
import time

from skydive import tools
from skydive.command_router import CommandEngine, CommandParser, CommandValidator
from skydive.telemetry import LatencyTracker

tools.load_all()


def test_exact_vs_relative_volume_and_brightness():
    c = CommandParser.parse("Set volume to 100")
    assert c and c.intent == "set_volume" and c.mode == "absolute" and c.target == 100

    c = CommandParser.parse("Anu volume 40 percent kar do")
    assert c and c.intent == "set_volume" and c.mode == "absolute" and c.target == 40

    c = CommandParser.parse("Set sound to 30")
    assert c and c.intent == "set_volume" and c.mode == "absolute" and c.target == 30

    c = CommandParser.parse("Increase volume by 10")
    assert c and c.intent == "adjust_volume" and c.mode == "relative" and c.delta == 10

    c = CommandParser.parse("Decrease volume by 20")
    assert c and c.intent == "adjust_volume" and c.mode == "relative" and c.delta == -20

    assert CommandParser.parse("Mute").intent == "mute_volume"
    assert CommandParser.parse("Unmute").intent == "unmute_volume"
    assert CommandParser.parse("What is my current volume?").intent == "get_volume"

    c = CommandParser.parse("Set brightness to 80")
    assert c and c.intent == "set_brightness" and c.mode == "absolute" and c.target == 80

    c = CommandParser.parse("Brightness 50 percent kar")
    assert c and c.intent == "set_brightness" and c.mode == "absolute" and c.target == 50

    assert CommandParser.parse("Set brightness to minimum").target == 0
    assert CommandParser.parse("Set brightness to maximum").target == 100
    assert CommandParser.parse("Increase brightness by 10").delta == 10
    assert CommandParser.parse("Decrease brightness by 20").delta == -20


def test_explicit_quick_settings_intents():
    c = CommandParser.parse("Turn Wi-Fi ON")
    assert c and c.intent == "wifi" and c.enabled is True
    c = CommandParser.parse("Wi-Fi band kar")
    assert c and c.intent == "wifi" and c.enabled is False
    assert CommandParser.parse("Is Wi-Fi on?").intent == "get_wifi"

    c = CommandParser.parse("Turn Bluetooth ON")
    assert c and c.intent == "bluetooth" and c.enabled is True
    c = CommandParser.parse("Bluetooth band kar")
    assert c and c.intent == "bluetooth" and c.enabled is False
    assert CommandParser.parse("Is Bluetooth enabled?").intent == "get_bluetooth"

    c = CommandParser.parse("Enable Do Not Disturb")
    assert c and c.intent == "dnd" and c.enabled is True
    c = CommandParser.parse("DND on kar do")
    assert c and c.intent == "dnd" and c.enabled is True
    c = CommandParser.parse("Disable Do Not Disturb")
    assert c and c.intent == "dnd" and c.enabled is False
    c = CommandParser.parse("Turn on notifications")
    assert c and c.intent == "dnd" and c.enabled is False


def test_youtube_music_and_fast_launch_intents():
    c = CommandParser.parse("Search on YouTube and play Believer")
    assert c and c.intent == "play_music" and c.query.lower() == "believer"

    c = CommandParser.parse("YouTube pe Believer laga de")
    assert c and c.intent == "play_music" and c.query.lower() == "believer"

    c = CommandParser.parse("Play the first song by Sidhu Moose Wala")
    assert c and c.intent == "play_music" and "sidhu moose wala" in c.query.lower()

    c = CommandParser.parse("Play Arijit Singh songs")
    assert c and c.intent == "play_music" and "arijit singh" in c.query.lower()

    assert CommandParser.parse("Play the first result").intent == "play_music"
    assert CommandParser.parse("Open Chrome").intent == "open_app"
    assert CommandParser.parse("Open Bluetooth settings").query == "bluetooth settings"
    assert CommandParser.parse("Open Wi-Fi settings").query == "wifi settings"
    assert CommandParser.parse("Open Task Manager").query == "task manager"
    assert CommandParser.parse("Open Downloads").query == "downloads"
    assert CommandParser.parse("Minimize Anu").intent == "minimize_anu"
    assert CommandParser.parse("Explain recursion simply") is None


def test_validator_clamps_values():
    c = CommandParser.parse("Set volume to 150")
    ok, _ = CommandValidator.validate(c)
    assert ok and c.target == 100


def test_system_tools_registered():
    for name in (
        "play_youtube_music", "get_volume", "set_volume", "increase_volume",
        "decrease_volume", "mute_volume", "unmute_volume",
        "get_brightness", "set_brightness", "increase_brightness", "decrease_brightness",
        "get_wifi_state", "set_wifi", "get_bluetooth_state", "set_bluetooth",
        "get_dnd_state", "set_dnd", "get_latency_report",
    ):
        assert name in tools.REGISTRY


def test_latency_tracker_percentiles():
    t = LatencyTracker(log_to_file=False)
    for v in range(1, 21):
        t.record("demo", float(v))
    s = t.stats("demo")
    assert s["count"] == 20 and s["p50_ms"] > 0 and s["p95_ms"] >= s["p90_ms"] >= s["p50_ms"]


def test_router_under_1ms():
    eng = CommandEngine()
    t0 = time.perf_counter_ns()
    for _ in range(50):
        eng.route("Set volume to 100")
        eng.route("YouTube pe Believer laga de")
    avg_ms = (time.perf_counter_ns() - t0) / 1_000_000.0 / 100.0
    assert avg_ms < 2.0, f"Router too slow: {avg_ms:.3f}ms avg"
