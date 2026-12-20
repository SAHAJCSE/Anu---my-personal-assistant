from skydive.agent import Agent
from skydive.providers import Provider, ToolCall, Turn


class ScriptedProvider(Provider):
    """Replays prepared turns; records what the agent feeds back."""
    def __init__(self, turns):
        self.turns, self.results, self.users = list(turns), [], []

    def add_user(self, text): self.users.append(text)
    def complete(self, system, tool_schemas, on_text):
        self.system = system
        t = self.turns.pop(0)
        if on_text and t.text:
            on_text(t.text)
        return t
    def add_tool_results(self, results): self.results.append(results)
    def trim(self, limit): pass


def test_tool_loop(ctx):
    prov = ScriptedProvider([Turn("Adding.", [ToolCall("t1", "add_task", {"title": "Revise DBMS"})]),
                             Turn("Done, task add ho gaya.")])
    seen, streamed = [], []
    out = Agent(ctx, prov).chat("add task revise DBMS", on_text=streamed.append, on_tool=lambda n, a: seen.append(n))
    assert "task add ho gaya" in out and seen == ["add_task"] and streamed
    assert ctx.memory.list_tasks()[0]["title"] == "Revise DBMS"
    call, result, is_err = prov.results[0][0]
    assert call.name == "add_task" and "added" in result and not is_err


def test_errors_flagged(ctx):
    prov = ScriptedProvider([Turn("", [ToolCall("t", "read_text_file", {"path": "/etc/hostname"})]), Turn("ok")])
    Agent(ctx, prov).chat("read it")
    assert prov.results[0][0][2] is True  # BLOCKED -> is_error


def test_step_limit(ctx):
    ctx.settings.max_tool_steps = 3
    prov = ScriptedProvider([Turn("", [ToolCall("x", "list_tasks", {})])] * 3)
    assert "too many tool steps" in Agent(ctx, prov).chat("loop")


def test_system_prompt_has_profile_and_memory(ctx):
    from skydive.prompts import build_system_prompt
    ctx.memory.remember("goal", "ship AIToolHub")
    p = build_system_prompt(ctx)
    assert "SKYDIVE" in p and "ship AIToolHub" in p and "Hinglish" in p
