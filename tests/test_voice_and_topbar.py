from skydive import tools
from skydive.agent import Agent
from skydive.permissions import Gate
from skydive.providers import GeminiProvider, Provider, ToolCall, Turn
from skydive.voice import SentenceChunker, Speaker, _clean_for_speech

tools.load_all()


def test_clean_for_speech_strips_markdown_and_emoji():
    assert _clean_for_speech("Hello **Sahaj**! ✅ `ok`") == "Hello Sahaj! ok"


def test_sentence_chunker_skips_empty_emoji_chunks():
    spoken = []
    c = SentenceChunker(spoken.append)
    c.feed("✅! ")
    c.feed("Hi there. ")
    c.flush()
    assert spoken == ["Hi there."]


def test_speaker_accepts_pitch_and_rate():
    s = Speaker("en-US-AnaNeural", pitch="+4Hz", rate="+5%")
    assert s.voice == "en-US-AnaNeural"
    assert s.pitch == "+4Hz"
    assert s.rate == "+5%"


def test_gate_auto_approve_toggle():
    asked = []
    g = Gate(ask=lambda d, a: (asked.append(d), "n")[1], auto_approve=False)
    assert g.confirm("k", "do thing") is False
    assert asked == ["do thing"]
    g.auto_approve = True
    assert g.confirm("k", "do thing 2") is True
    assert len(asked) == 1


def test_gui_tools_registered():
    for name in (
        "see_screen", "click_at", "type_text", "press_key", "scroll_screen",
        "media_control", "focus_window", "list_open_windows",
        "minimize_window", "maximize_window", "restore_window",
        "close_window", "browser_action", "search_web",
    ):
        assert name in tools.REGISTRY


def test_scroll_units_and_search_url(ctx, monkeypatch):
    from skydive.tools import gui
    assert gui._normalize_scroll_clicks(-5) == -600
    assert gui._normalize_scroll_clicks(3) == 360
    assert gui._normalize_scroll_clicks(-500) == -500

    opened = []
    monkeypatch.setattr(gui, "open_url_in_browser", lambda url, browser="brave": (opened.append((url, browser)), browser)[1])
    out = tools.run("search_web", ctx, {"query": "lofi beats", "site": "youtube"})
    assert "youtube" in out.lower() and "brave" in out.lower()
    assert opened == [("https://www.youtube.com/results?search_query=lofi+beats", "brave")]

    out_lc = tools.run("open_site", ctx, {"name": "leetcode"})
    assert "leetcode" in out_lc.lower() and "brave" in out_lc.lower()
    assert opened[-1] == ("https://leetcode.com", "brave")

    monkeypatch.setattr(gui, "fetch_leetcode_potd", lambda: ("Two Sum", "https://leetcode.com/problems/two-sum/"))
    out_potd = tools.run("open_site", ctx, {"name": "potd"})
    assert "Two Sum" in out_potd and "brave" in out_potd.lower()
    assert opened[-1] == ("https://leetcode.com/problems/two-sum/", "brave")



def test_see_screen_and_attachments(ctx):
    out = tools.run("see_screen", ctx, {})
    assert "Screenshot captured" in out
    assert len(ctx.attachments) == 1
    data, mime = ctx.attachments[0]
    assert mime == "image/jpeg" and len(data) > 1000

    p = GeminiProvider("k", "m")
    p.add_user("look")
    p.add_tool_results([(ToolCall("c1", "see_screen", {}), out, False)])
    p.add_attachments(ctx.attachments)
    assert len(p.history[-1].parts) == 2


def test_resample_to_16k():
    import numpy as np
    from skydive.voice import Listener
    src = np.zeros(44100, dtype="float32")
    out = Listener._resample_to_16k(src, 44100)
    assert len(out) == 16000


def test_startup_command_uses_pythonw():
    from skydive.startup import startup_command
    cmd = startup_command()
    assert "main.py" in cmd and "--topbar" in cmd


def test_open_app_still_blocks_destructive(ctx):
    assert "not in the allow-list" in tools.run("open_app", ctx, {"name": "rm"})
    assert "not in the allow-list" in tools.run("open_app", ctx, {"name": "del"})
    assert "not in the allow-list" in tools.run("open_app", ctx, {"name": "chrome && calc"})


def test_controller_tool_captions():
    from skydive.controller import describe_tool_action
    assert "Brave" in describe_tool_action("open_app", {"name": "Brave"})[1]
    assert "YouTube" in describe_tool_action("open_url", {"url": "https://www.youtube.com/results?search_query=lofi"})[1]
    assert "screen" in describe_tool_action("see_screen", {})[1].lower()
    assert "Clicking" in describe_tool_action("click_at", {"x": 100, "y": 200})[0]


def test_language_selector_prompt_modes(ctx):
    from skydive.prompts import build_system_prompt
    ctx.settings.language = "english"
    p_en = build_system_prompt(ctx)
    assert "ONLY in fluent, natural native English" in p_en
    ctx.settings.language = "hinglish"
    p_hi = build_system_prompt(ctx)
    assert "strictly in Roman script" in p_hi
    assert "Never use Devanagari" in p_hi


def test_calculate_tool(ctx):
    assert tools.run("calculate", ctx, {"expression": "346/500*100"}) == "69.2"
    assert tools.run("calculate", ctx, {"expression": "346 out of 500"}) == "69.2"
    assert tools.run("calculate", ctx, {"expression": "349-500"}) == "-151"
    assert tools.run("calculate", ctx, {"expression": "15% of 200"}) == "30"
    assert "ERROR" in tools.run("calculate", ctx, {"expression": "1/0"})
    assert "ERROR" in tools.run("calculate", ctx, {"expression": "__import__('os').system('dir')"})


def test_audio_to_wav_and_provider_audio():
    import numpy as np
    from skydive.voice import audio_to_wav_bytes
    wav = audio_to_wav_bytes(np.zeros(1600, dtype="float32"), 16000)
    assert wav[:4] == b"RIFF" and wav[8:12] == b"WAVE" and len(wav) > 44

    p = GeminiProvider("k", "m")
    p.add_user_audio(wav, mime_type="audio/wav", hint="test")
    assert p.history[-1].role == "user"
    assert len(p.history[-1].parts) == 2


def test_model_choices_and_404_fallback():
    from skydive.controller import MODEL_CHOICES, _clean_caption_text
    assert "gemini-2.5-pro" not in MODEL_CHOICES
    assert "gemini-3.5-flash-lite" in MODEL_CHOICES
    assert _clean_caption_text("Hello **Anu** `ok`") == "Hello Anu ok"

    class NotFound(Exception):
        code = 404

    class OkResp:
        candidates = []

    class FakeModels:
        def __init__(self):
            self.seen = []
        def generate_content_stream(self, model, contents, config):
            self.seen.append(model)
            if model == "gemini-old":
                raise NotFound("404 not found")
            return iter([OkResp()])

    class FakeClient:
        def __init__(self):
            self.models = FakeModels()

    fc = FakeClient()
    p = GeminiProvider("k", "gemini-old", client=fc)
    p.add_user("hi")
    p.complete("sys", [], None)
    assert fc.models.seen == ["gemini-old", "gemini-3.5-flash-lite"]
    assert p.model == "gemini-3.5-flash-lite"


def test_hands_free_stays_on_across_cancel_and_mic_click():
    from skydive.controller import AgentController
    from skydive.memory import Memory

    c = AgentController()
    c.mem = Memory(":memory:")
    c.hands_free = True
    c.mem.set_meta("hands_free", "1")
    c.cancel()
    assert c.hands_free is True
    c.listen_once()
    assert c.hands_free is True
    assert c.mem.get_meta("hands_free") == "1"
    c.toggle_hands_free(False)
    assert c.hands_free is False
    assert c.mem.get_meta("hands_free") == "0"


def test_free_providers_and_openai_compat(tmp_path, monkeypatch):
    from skydive.config import Settings, save_env_value
    from skydive.providers import FREE_PROVIDERS, OpenAICompatProvider, make_provider

    for pid in ("gemini", "groq", "deepseek", "openrouter", "cerebras", "mistral", "custom"):
        meta = FREE_PROVIDERS[pid]
        assert meta["signup_url"].startswith("https://")
        assert meta["default_model"] in meta["fast_models"]

    s = Settings(groq_api_key="gsk_test", deepseek_api_key="ds_test", openrouter_api_key="or_test")
    assert make_provider(s, "groq").name == "groq"
    assert make_provider(s, "deepseek").name == "deepseek"
    assert make_provider(s, "openrouter").name == "openrouter"

    env_file = tmp_path / ".env"
    save_env_value("GROQ_API_KEY", "abc123", path=env_file)
    save_env_value("GROQ_API_KEY", "xyz789", path=env_file)
    assert env_file.read_text(encoding="utf-8").strip() == "GROQ_API_KEY=xyz789"

    # Mock SSE streaming + tool call delta
    import json
    import requests

    class FakeResp:
        ok = True
        status_code = 200
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def iter_lines(self, decode_unicode=True):
            events = [
                {"choices": [{"delta": {"content": "Hi "}}]},
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "t1", "function": {"name": "calc", "arguments": '{"x":'}}]}}]},
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": ' 1}'}}]}}]},
            ]
            for ev in events:
                yield "data: " + json.dumps(ev)
            yield "data: [DONE]"

    monkeypatch.setattr(requests, "post", lambda *a, **kw: FakeResp())
    p = OpenAICompatProvider("groq", "k", "llama-3.3-70b-versatile", "https://api.groq.com/openai/v1")
    p.add_user("yo")
    got = []
    turn = p.complete("sys", [], got.append)
    assert turn.text == "Hi " and got == ["Hi "]
    assert len(turn.calls) == 1 and turn.calls[0].name == "calc" and turn.calls[0].args == {"x": 1}







