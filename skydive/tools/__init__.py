"""Tool registry. Each tool is a plain function fn(ctx, **args) -> str registered with @tool."""
from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any, Callable

MAX_RESULT_CHARS = 8000

_JSON_TYPE_MAP: dict[str, Any] = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
    "array": list,
    "object": dict,
}
_VALIDATOR_CACHE: dict[str, Any] = {}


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
        _VALIDATOR_CACHE.pop(name, None)
        REGISTRY[name] = Tool(name, description, properties or {}, required or [], fn)
        return fn
    return deco


def _get_validator(t: Tool):
    if t.name in _VALIDATOR_CACHE:
        return _VALIDATOR_CACHE[t.name]
    try:
        from pydantic import ConfigDict, Field, create_model

        fields: dict[str, tuple[Any, Any]] = {}
        req = set(t.required or [])
        for pname, pspec in (t.properties or {}).items():
            ptype = _JSON_TYPE_MAP.get(str((pspec or {}).get("type", "string")).lower(), Any)
            if pname in req:
                fields[pname] = (ptype, ...)
            else:
                fields[pname] = (ptype | None, Field(default=None))
        model = create_model(
            f"ToolArgs_{t.name}",
            __config__=ConfigDict(extra="allow", strict=False),
            **fields,
        )
        _VALIDATOR_CACHE[t.name] = model
        return model
    except Exception:
        _VALIDATOR_CACHE[t.name] = None
        return None


def validate_tool_args(t: Tool, raw_args: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """Validate tool arguments with Pydantic against the tool's JSON schema."""
    validator = _get_validator(t)
    if validator is None:
        return raw_args, ""
    try:
        model = validator(**raw_args)
        # Preserve only keys provided by caller (with coerced types)
        cleaned = {k: getattr(model, k) for k in raw_args if hasattr(model, k)}
        for k in (t.required or []):
            if k not in cleaned:
                cleaned[k] = getattr(model, k)
        return cleaned, ""
    except Exception as e:
        return None, f"ERROR: invalid arguments for {t.name}: {e}"


def load_all() -> None:
    for mod in (
        "desktop", "files", "shell", "tasks", "github", "memory_tools",
        "devtools", "gui", "math_tools", "system_tools", "whatsapp_tools", "email_tools",
        "integrations_tools",
    ):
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
    validated, err = validate_tool_args(t, args or {})
    if err or validated is None:
        return err or f"ERROR: invalid arguments for {name}"
    try:
        from ..telemetry import tracker
        with tracker.measure(f"tool.{name}"):
            out = str(t.fn(ctx, **validated))
    except TypeError as e:
        return f"ERROR: bad arguments for {name}: {e}"
    except Exception as e:  # never crash the agent loop
        from ..memory import redact_secrets
        return f"ERROR: {type(e).__name__}: {redact_secrets(str(e))}"
    return out if len(out) <= MAX_RESULT_CHARS else out[:MAX_RESULT_CHARS] + "\n...[truncated]"
