import pytest

from skydive.command_router import CommandEngine, CommandParser, split_commands


@pytest.mark.parametrize("text", ["sleep", "sleep my laptop", "put my laptop to sleep",
                                  "Anu, please sleep the pc", "laptop ko sula do", "laptop sleep karo"])
def test_sleep(text):
    assert CommandParser.parse(text).intent == "sleep_pc"


@pytest.mark.parametrize("text,count", [
    ("open notepad and calculator then sleep my laptop", 3),
    ("volume 30 aur phir open chrome", 2),
    ("play rock and roll", 1),
    ("turn on wifi and tell me a joke", 1),
])
def test_split(text, count):
    assert len(split_commands(text)) == count


def test_partial_match_goes_to_llm():
    assert CommandEngine().route("turn on wifi and tell me a joke") is None


@pytest.mark.parametrize("text,action", [
    ("open system performance", "task_manager"),
    ("system performance", "task_manager"),
    ("cpu usage", "task_manager"),
    ("show desktop", "show_desktop"),
    ("clipboard history", "clipboard_history"),
    ("take screenshot", "screenshot_snip"),
    ("quick settings", "quick_settings"),
    ("next desktop", "next_desktop"),
])
def test_win_shortcuts(text, action):
    cmd = CommandParser.parse(text)
    assert cmd is not None and cmd.intent == "win_shortcut" and cmd.query == action


@pytest.mark.parametrize("text,lang", [
    ("speak in hindi", "hindi"),
    ("hindi mein baat karo", "hindi"),
    ("switch language to english", "english"),
    ("talk in hinglish", "hinglish"),
    ("change language to hindi", "hindi"),
])
def test_language_switch_commands(text, lang):
    cmd = CommandParser.parse(text)
    assert cmd is not None and cmd.intent == "set_language" and cmd.query == lang


def test_language_switch_updates_prompt_and_tts_voice():
    from types import SimpleNamespace
    from skydive.controller import AgentController
    from skydive.prompts import build_system_prompt

    ctrl = AgentController()
    ctrl.settings = SimpleNamespace(language="hinglish", config_dir=SimpleNamespace(), default_browser="brave")
    ctrl.tts_voice = "en-US-JennyNeural"
    ctrl.set_pref("language", "hindi")
    assert ctrl.language == "hindi"
    assert ctrl.tts_voice == "hi-IN-SwaraNeural"

    ctrl.set_pref("language", "english")
    assert ctrl.language == "english"
    assert ctrl.tts_voice == "en-IN-NeerjaExpressiveNeural"

    # Verify prompt rule reflects Hindi Devanagari mode
    class _FakeMem:
        def list_projects(self): return []
        def list_tasks(self): return []
        def recall(self, limit=40): return []
    from pathlib import Path
    ctx = SimpleNamespace(
        settings=SimpleNamespace(language="hindi", config_dir=Path("config"), default_browser="brave"),
        memory=_FakeMem(),
    )
    prompt = build_system_prompt(ctx)
    assert "Devanagari" in prompt


@pytest.mark.parametrize("phrase,exp_intent,exp_query", [
    ("take ss", "win_shortcut", "screenshot_clipboard"),
    ("paste ss", "win_shortcut", "paste"),
    ("paste screenshot", "win_shortcut", "paste"),
    ("click photo", "camera_photo", ""),
    ("photo khicho", "camera_photo", ""),
    ("open pictures", "open_app", "pictures"),
    ("open yt carryminati", "yt_channel", "carryminati"),
    ("open yt carryminati subscribe them", "yt_channel", "carryminati"),
    ("subscribe them", "yt_subscribe", ""),
])
def test_ss_paste_camera_folder_and_yt_commands(phrase, exp_intent, exp_query):
    cmd = CommandParser.parse(phrase)
    assert cmd is not None, f"Failed to parse {phrase!r}"
    assert cmd.intent == exp_intent
    if exp_query:
        assert cmd.query.lower() == exp_query.lower()


@pytest.mark.parametrize("phrase,exp_query", [
    ("open my portfolio", "portfolio"),
    ("open duwarka portfolio", "duwarka portfolio"),
    ("open duwarkadev", "duwarkadev"),
    ("open fintrack", "fintrack"),
    ("open my rival", "rival"),
    ("open claude", "claude"),
    ("open ai studio", "ai studio"),
    ("open my rival github", "rival github"),
])
def test_custom_site_shortcuts(phrase, exp_query):
    cmd = CommandParser.parse(phrase)
    assert cmd is not None and cmd.intent == "open_app"
    assert cmd.query == exp_query
