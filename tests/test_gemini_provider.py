"""Exercises the real google-genai types with a fake client (no network)."""
import pytest

pytest.importorskip("google.genai")
from google.genai import types as T  # noqa: E402

from skydive import providers, tools  # noqa: E402
from skydive.providers import GeminiProvider, ToolCall  # noqa: E402

tools.load_all()


def resp(*parts):
    return T.GenerateContentResponse(candidates=[T.Candidate(content=T.Content(role="model", parts=list(parts)))])


class FakeModels:
    def __init__(self, scripts): self.scripts, self.seen = list(scripts), []
    def generate_content_stream(self, model, contents, config):
        self.seen.append((model, list(contents), config))
        step = self.scripts.pop(0)
        if isinstance(step, Exception):
            raise step
        yield from step


class FakeClient:
    def __init__(self, scripts): self.models = FakeModels(scripts)


class Boom(Exception):
    code = 429


def test_text_and_function_call_roundtrip():
    fc = T.Part(function_call=T.FunctionCall(id="c1", name="add_task", args={"title": "x"}))
    client = FakeClient([[resp(T.Part(text="Adding ")), resp(T.Part(text="now."), fc)],
                         [resp(T.Part(text="Done."))]])
    p = GeminiProvider("k", "m", client=client)
    got = []
    p.add_user("add x")
    turn = p.complete("sys", tools.schemas(), got.append)
    assert turn.text == "Adding now." and got == ["Adding ", "now."]
    assert turn.calls == [ToolCall("c1", "add_task", {"title": "x"})]
    p.add_tool_results([(turn.calls[0], "Task #1 added", False)])
    last = p.history[-1]
    assert last.role == "user" and last.parts[0].function_response.name == "add_task"
    assert last.parts[0].function_response.response == {"result": "Task #1 added"}
    assert p.complete("sys", tools.schemas(), None).text == "Done."
    # config really carried all 27 tool declarations and disabled auto function calling
    cfg = client.models.seen[0][2]
    assert len(cfg.tools[0].function_declarations) == len(tools.REGISTRY)
    assert cfg.automatic_function_calling.disable is True


def test_retry_on_429(monkeypatch):
    monkeypatch.setattr(providers.time, "sleep", lambda s: None)
    client = FakeClient([Boom("rate"), [resp(T.Part(text="ok"))]])
    p = GeminiProvider("k", "m", client=client)
    p.add_user("hi")
    assert p.complete("s", [], None).text == "ok"


def test_non_retryable_raises():
    class Bad(Exception):
        code = 400
    p = GeminiProvider("k", "m", client=FakeClient([Bad("no")]))
    p.add_user("hi")
    with pytest.raises(Bad):
        p.complete("s", [], None)


def test_empty_response_keeps_history_valid():
    p = GeminiProvider("k", "m", client=FakeClient([[T.GenerateContentResponse(candidates=[])]]))
    p.add_user("hi")
    assert "empty response" in p.complete("s", [], None).text and p.history == []


def test_trim_never_starts_on_tool_result():
    p = GeminiProvider("k", "m", client=FakeClient([]))
    fr = T.Content(role="user", parts=[T.Part(function_response=T.FunctionResponse(name="a", response={"result": "x"}))])
    p.history = [T.Content(role="user", parts=[T.Part(text="q1")]),
                 T.Content(role="model", parts=[T.Part(function_call=T.FunctionCall(name="a", args={}))]), fr,
                 T.Content(role="model", parts=[T.Part(text="a1")]),
                 T.Content(role="user", parts=[T.Part(text="q2")])]
    p.trim(3)
    assert p.history[0].parts[0].text == "q2"


def test_thought_parts_not_spoken():
    thought = T.Part(text="thinking...", thought=True)
    p = GeminiProvider("k", "m", client=FakeClient([[resp(thought, T.Part(text="Answer."))]]))
    p.add_user("hi"); got = []
    assert p.complete("s", [], got.append).text == "Answer." and got == ["Answer."]


def test_make_provider_errors():
    from skydive.config import Settings
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        providers.make_provider(Settings(provider="gemini", gemini_api_key=""))
    with pytest.raises(RuntimeError, match="Unknown"):
        providers.make_provider(Settings(provider="nope"))
    assert providers.make_provider(Settings(provider="gemini", gemini_api_key="k")).name == "gemini"
