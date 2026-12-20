"""Tool registry. Each tool is a plain function fn(ctx, **args) -> str registered with @tool."""
from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Callable

MAX_RESULT_CHARS = 8000


@dataclass
class Tool:
    name: str
    description: str
    properties: dict
    required: list[str]
    fn: Callable


REGISTRY: dict[str, Tool] = {}


def tool(name: str, description: str, properties: dict | None = None, required: list[str] | None = None):
    def deco(fn):
        REGISTRY[name] = Tool(name, description, properties or {}, required or [], fn)
        return fn
    return deco


def load_all() -> None:
    for mod in ("desktop", "files", "shell", "tasks", "github", "memory_tools", "devtools", "gui", "math_tools", "system_tools"):
        importlib.import_module(f"skydive.tools.{mod}")


def schemas() -> list[dict]:
    return [
        {"name": t.name, "description": t.description,
         "input_schema": {"type": "object", "properties": t.properties, "required": t.required}}
        for t in REGISTRY.values()
    ]


def run(name: str, ctx, args: dict) -> str:
    t = REGISTRY.get(name)
    if not t:
        return f"ERROR: unknown tool '{name}'"
    if args is not None and not isinstance(args, dict):
        return f"ERROR: bad arguments for {name}: expected object"
    try:
        out = str(t.fn(ctx, **(args or {})))
    except TypeError as e:
        return f"ERROR: bad arguments for {name}: {e}"
    except Exception as e:  # never crash the agent loop
        from ..memory import redact_secrets
        return f"ERROR: {type(e).__name__}: {redact_secrets(str(e))}"
    return out if len(out) <= MAX_RESULT_CHARS else out[:MAX_RESULT_CHARS] + "\n...[truncated]"
