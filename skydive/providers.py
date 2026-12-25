"""LLM providers. SKYDIVE/Anu talks to this small interface so the brain is swappable.

Supports:
- Google Gemini (default, native audio + vision + tools)
- Groq (ultra-fast free tier, OpenAI-compatible)
- DeepSeek (OpenAI-compatible)
- OpenRouter (many `:free` models, OpenAI-compatible)
- Cerebras (ultra-fast free tier, OpenAI-compatible)
- Mistral (free Experiment tier, OpenAI-compatible)
- Custom OpenAI-compatible endpoint
- Anthropic Claude (optional)
"""
from __future__ import annotations

import base64
import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable


_HTTP_LOCK = threading.Lock()
_HTTP_SESSION = None


def _get_http_session():
    """Shared keep-alive requests.Session for connection pooling across STT & LLM calls."""
    global _HTTP_SESSION
    with _HTTP_LOCK:
        if _HTTP_SESSION is None:
            import requests
            from requests.adapters import HTTPAdapter
            sess = requests.Session()
            adapter = HTTPAdapter(pool_connections=6, pool_maxsize=12)
            sess.mount("https://", adapter)
            sess.mount("http://", adapter)
            _HTTP_SESSION = sess
        return _HTTP_SESSION


def _http_post(url: str, **kwargs):
    """Use shared keep-alive Session unless requests.post was mocked/monkeypatched."""
    import requests
    if getattr(requests.post, "__module__", "") != "requests.api":
        return requests.post(url, **kwargs)
    return _get_http_session().post(url, **kwargs)


def supports_vision(provider: str, model: str = "") -> bool:
    """Return True if the selected provider + model accepts image attachments."""
    p = (provider or "").lower().strip()
    m = (model or "").lower().strip()
    if p in ("gemini", "anthropic"):
        return True
    if p == "groq":
        return any(k in m for k in ("llama-4", "scout", "maverick", "vision"))
    if p in ("openrouter", "custom", "ollama", "mistral"):
        return any(k in m for k in ("gemini", "gpt-4o", "gpt-4.1", "claude-3", "claude-4", "llama-4", "pixtral", "vision", "-vl", "llava", "gemma-3"))
    return False


FREE_PROVIDERS: dict[str, dict[str, Any]] = {
    "gemini": {
        "label": "Google Gemini",
        "base_url": "",
        "env_key": "GEMINI_API_KEY",
        "model_env": "SKYDIVE_GEMINI_MODEL",
        "default_model": "gemini-3.5-flash-lite",
        "fast_models": [
            "gemini-3.5-flash-lite",
            "gemini-2.5-flash-lite",
            "gemini-2.5-flash",
            "gemini-3.5-flash",
            "gemini-3.6-flash",
        ],
        "signup_url": "https://aistudio.google.com/apikey",
        "note": "Fastest free tier · Vision + tools + audio STT",
    },
    "groq": {
        "label": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "env_key": "GROQ_API_KEY",
        "model_env": "SKYDIVE_GROQ_MODEL",
        "default_model": "llama-3.3-70b-versatile",
        "fast_models": [
            "llama-3.1-8b-instant",
            "meta-llama/llama-4-scout-17b-16e-instruct",
            "llama-3.3-70b-versatile",
        ],
        "signup_url": "https://console.groq.com/keys",
        "note": "Ultra-fast LPU speed · Llama 4 Scout supports vision",
    },
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "env_key": "DEEPSEEK_API_KEY",
        "model_env": "SKYDIVE_DEEPSEEK_MODEL",
        "default_model": "deepseek-chat",
        "fast_models": ["deepseek-chat", "deepseek-reasoner"],
        "signup_url": "https://platform.deepseek.com/api_keys",
        "note": "Fast reasoning & coding (or free via OpenRouter)",
    },
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "env_key": "OPENROUTER_API_KEY",
        "model_env": "SKYDIVE_OPENROUTER_MODEL",
        "default_model": "meta-llama/llama-3.3-70b-instruct:free",
        "fast_models": [
            "meta-llama/llama-3.3-70b-instruct:free",
            "deepseek/deepseek-chat-v3-0324:free",
            "google/gemini-2.0-flash-exp:free",
            "qwen/qwen-2.5-72b-instruct:free",
        ],
        "signup_url": "https://openrouter.ai/keys",
        "note": "Free `:free` models incl. DeepSeek & Llama",
    },
    "cerebras": {
        "label": "Cerebras",
        "base_url": "https://api.cerebras.ai/v1",
        "env_key": "CEREBRAS_API_KEY",
        "model_env": "SKYDIVE_CEREBRAS_MODEL",
        "default_model": "llama-3.3-70b",
        "fast_models": ["llama-3.3-70b", "llama3.1-8b"],
        "signup_url": "https://cloud.cerebras.ai",
        "note": "Free tier · 2,000+ tok/s blazing fast",
    },
    "mistral": {
        "label": "Mistral AI",
        "base_url": "https://api.mistral.ai/v1",
        "env_key": "MISTRAL_API_KEY",
        "model_env": "SKYDIVE_MISTRAL_MODEL",
        "default_model": "mistral-small-latest",
        "fast_models": ["mistral-small-latest", "open-mistral-nemo"],
        "signup_url": "https://console.mistral.ai/api-keys/",
        "note": "Free Experiment tier · Fast & clean",
    },
    "ollama": {
        "label": "Ollama (Local LLM)",
        "base_url": "http://localhost:11434/v1",
        "env_key": "",
        "model_env": "SKYDIVE_OLLAMA_MODEL",
        "default_model": "qwen3.5:4b",
        "fast_models": ["qwen3.5:4b", "llama3.2", "qwen2.5:3b"],
        "signup_url": "https://ollama.com",
        "note": "100% local & private · Zero API rate limits",
    },
    "custom": {
        "label": "Custom (OpenAI-compat)",
        "base_url": "",
        "env_key": "CUSTOM_API_KEY",
        "model_env": "SKYDIVE_CUSTOM_MODEL",
        "default_model": "gpt-4o-mini",
        "fast_models": ["gpt-4o-mini"],
        "signup_url": "https://api.together.xyz/settings/api-keys",
        "note": "Together, Fireworks, Ollama, LM Studio, etc.",
    },
}


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class Turn:
    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)


class Provider:
    name = "base"

    def add_user(self, text: str) -> None: ...
    def complete(self, system: str, tool_schemas: list[dict], on_text: Callable[[str], None] | None) -> Turn: ...
    def add_tool_results(self, results: list[tuple[ToolCall, str, bool]]) -> None: ...
    def trim(self, limit: int) -> None: ...
    def ping(self) -> str: ...


# ------------------------------------------------------------------ Gemini (zero-import fast REST + optional SDK client)
@dataclass
class _RestFnCall:
    id: str = ""
    name: str = ""
    args: dict = field(default_factory=dict)


@dataclass
class _RestFnResp:
    id: str = ""
    name: str = ""
    response: dict = field(default_factory=dict)


@dataclass
class _RestInlineData:
    data: bytes = b""
    mime_type: str = "application/octet-stream"


@dataclass
class _RestPart:
    text: str | None = None
    thought: bool = False
    thought_signature: str = ""
    function_call: _RestFnCall | None = None
    function_response: _RestFnResp | None = None
    inline_data: _RestInlineData | None = None

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any]
        if self.function_call is not None:
            fc: dict[str, Any] = {"name": self.function_call.name, "args": self.function_call.args or {}}
            if self.function_call.id:
                fc["id"] = self.function_call.id
            out = {"functionCall": fc}
        elif self.function_response is not None:
            fr: dict[str, Any] = {"name": self.function_response.name, "response": self.function_response.response}
            if self.function_response.id:
                fr["id"] = self.function_response.id
            out = {"functionResponse": fr}
        elif self.inline_data is not None:
            out = {
                "inlineData": {
                    "mimeType": self.inline_data.mime_type,
                    "data": base64.b64encode(self.inline_data.data).decode("ascii"),
                }
            }
        else:
            out = {"text": self.text or ""}
            if self.thought:
                out["thought"] = True
        if self.thought_signature:
            out["thoughtSignature"] = self.thought_signature
        return out


@dataclass
class _RestContent:
    role: str
    parts: list[_RestPart] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {"role": self.role, "parts": [p.to_json() for p in self.parts]}


class GeminiProvider(Provider):
    name = "gemini"
    RETRY_CODES = (429, 500, 503)
    BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

    def __init__(self, api_key: str, model: str, max_tokens: int = 2048, client=None):
        self.api_key = api_key
        self.model, self.max_tokens = model, max_tokens
        self.client = client
        self.types = None
        if client is not None:
            from google.genai import types
            self.types = types
        self.history: list = []

    def add_user(self, text: str) -> None:
        if self.types is not None:
            t = self.types
            self.history.append(t.Content(role="user", parts=[t.Part(text=text)]))
        else:
            self.history.append(_RestContent(role="user", parts=[_RestPart(text=text)]))

    def add_user_audio(self, audio_bytes: bytes, mime_type: str = "audio/wav", hint: str = "") -> None:
        if self.types is not None:
            t = self.types
            parts = [t.Part.from_bytes(data=audio_bytes, mime_type=mime_type)]
            if hint:
                parts.append(t.Part(text=hint))
            self.history.append(t.Content(role="user", parts=parts))
        else:
            parts = [_RestPart(inline_data=_RestInlineData(data=audio_bytes, mime_type=mime_type))]
            if hint:
                parts.append(_RestPart(text=hint))
            self.history.append(_RestContent(role="user", parts=parts))

    def _config(self, system: str, tool_schemas: list[dict], max_tokens: int | None = None):
        t = self.types
        decls = [t.FunctionDeclaration(name=s["name"], description=s["description"],
                                       parameters_json_schema=s["input_schema"]) for s in tool_schemas]
        return t.GenerateContentConfig(
            system_instruction=system, tools=[t.Tool(function_declarations=decls)] if decls else None,
            max_output_tokens=max_tokens or self.max_tokens,
            automatic_function_calling=t.AutomaticFunctionCallingConfig(disable=True))

    def _complete_rest(self, system: str, tool_schemas: list[dict], on_text, max_tokens: int | None = None) -> Turn:
        eff_tokens = max_tokens or self.max_tokens
        if tool_schemas:
            eff_tokens = max(1024, eff_tokens)
        payload: dict[str, Any] = {
            "contents": [c.to_json() for c in self.history],
            "generationConfig": {"maxOutputTokens": eff_tokens},
        }
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        if tool_schemas:
            payload["tools"] = [{
                "functionDeclarations": [
                    {
                        "name": s["name"],
                        "description": s["description"],
                        "parametersJsonSchema": s["input_schema"],
                    }
                    for s in tool_schemas
                ]
            }]
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.api_key,
        }

        for attempt in range(3):
            parts: list[_RestPart] = []
            streamed = False
            url = f"{self.BASE_URL}/models/{self.model}:streamGenerateContent?alt=sse"
            try:
                with _http_post(url, headers=headers, json=payload, stream=True, timeout=45) as resp:
                    if not resp.ok:
                        code = resp.status_code
                        from .memory import redact_secrets
                        err = RuntimeError(f"gemini HTTP {code}: {redact_secrets(resp.text[:240])}")
                        err.code = code  # type: ignore[attr-defined]
                        raise err
                    for raw in resp.iter_lines(decode_unicode=True):
                        if not raw or not raw.startswith("data:"):
                            continue
                        data_s = raw[5:].strip()
                        if not data_s or data_s == "[DONE]":
                            continue
                        try:
                            chunk = json.loads(data_s)
                        except json.JSONDecodeError:
                            continue
                        cands = chunk.get("candidates") or []
                        if not cands:
                            continue
                        raw_parts = (cands[0].get("content") or {}).get("parts") or []
                        for rp in raw_parts:
                            is_thought = bool(rp.get("thought"))
                            sig = str(rp.get("thoughtSignature") or "")
                            txt = rp.get("text")
                            fc = rp.get("functionCall")
                            if txt is not None:
                                parts.append(_RestPart(text=txt, thought=is_thought, thought_signature=sig))
                                if txt and not is_thought and on_text:
                                    streamed = True
                                    on_text(txt)
                            elif fc:
                                parts.append(_RestPart(
                                    thought_signature=sig,
                                    function_call=_RestFnCall(
                                        id=str(fc.get("id") or f"call_{len(parts)}"),
                                        name=str(fc.get("name") or ""),
                                        args=dict(fc.get("args") or {}),
                                    )
                                ))
                            elif sig:
                                parts.append(_RestPart(text="", thought=is_thought, thought_signature=sig))
                break
            except Exception as e:
                code = getattr(e, "code", None)
                if code == 404 and self.model != "gemini-3.5-flash-lite" and not streamed:
                    self.model = "gemini-3.5-flash-lite"
                    continue
                if code in self.RETRY_CODES and not streamed and attempt < 1:
                    time.sleep(0.25)
                    continue
                raise

        turn = Turn()
        for part in parts:
            if part.text and not part.thought:
                turn.text += part.text
            if part.function_call:
                fc = part.function_call
                turn.calls.append(ToolCall(fc.id or f"call_{len(turn.calls)}", fc.name, dict(fc.args or {})))
        if parts and (turn.text or turn.calls):
            self.history.append(_RestContent(role="model", parts=parts))
        else:
            turn.text = "(Gemini returned an empty response - possibly blocked or rate limited. Try again.)"
            if self.history:
                self.history.pop()
        return turn

    def complete(self, system, tool_schemas, on_text, max_tokens: int | None = None) -> Turn:
        if self.client is None or self.types is None:
            return self._complete_rest(system, tool_schemas, on_text, max_tokens=max_tokens)
        t, cfg = self.types, self._config(system, tool_schemas, max_tokens=max_tokens)
        for attempt in range(4):
            parts, streamed = [], False
            try:
                for chunk in self.client.models.generate_content_stream(
                        model=self.model, contents=self.history, config=cfg):
                    cand = (chunk.candidates or [None])[0]
                    if not cand or not cand.content or not cand.content.parts:
                        continue
                    for part in cand.content.parts:
                        parts.append(part)
                        if part.text and not part.thought and on_text:
                            streamed = True
                            on_text(part.text)
                break
            except Exception as e:
                code = getattr(e, "code", None)
                if code == 404 and self.model != "gemini-3.5-flash-lite" and not streamed:
                    self.model = "gemini-3.5-flash-lite"
                    continue
                if code in self.RETRY_CODES and not streamed and attempt < 1:
                    time.sleep(0.25)
                    continue
                raise
        turn = Turn()
        for part in parts:
            if part.text and not part.thought:
                turn.text += part.text
            if part.function_call:
                fc = part.function_call
                turn.calls.append(ToolCall(fc.id or f"call_{len(turn.calls)}", fc.name, dict(fc.args or {})))
        if parts and (turn.text or turn.calls):
            self.history.append(t.Content(role="model", parts=parts))
        else:
            turn.text = "(Gemini returned an empty response - possibly blocked or rate limited. Try again.)"
            self.history.pop()
        return turn

    def add_tool_results(self, results) -> None:
        if self.types is not None:
            t = self.types
            parts = [t.Part(function_response=t.FunctionResponse(
                id=call.id, name=call.name, response={"error": out} if is_err else {"result": out}))
                for call, out, is_err in results]
            self.history.append(t.Content(role="user", parts=parts))
        else:
            parts = [_RestPart(function_response=_RestFnResp(
                id=call.id, name=call.name, response={"error": out} if is_err else {"result": out}))
                for call, out, is_err in results]
            self.history.append(_RestContent(role="user", parts=parts))

    def add_attachments(self, attachments: list[tuple[bytes, str]]) -> None:
        if not attachments or not self.history:
            return
        if self.types is not None:
            t = self.types
            self.history[-1].parts.extend(
                t.Part.from_bytes(data=data, mime_type=mime) for data, mime in attachments
            )
        else:
            self.history[-1].parts.extend(
                _RestPart(inline_data=_RestInlineData(data=data, mime_type=mime)) for data, mime in attachments
            )

    def prune_ephemeral_media(self) -> None:
        """Drop raw image/audio bytes from completed turns to keep RAM tiny on low-memory PCs."""
        for msg in self.history:
            parts = getattr(msg, "parts", None) or []
            cleaned = []
            for p in parts:
                if getattr(p, "inline_data", None) is not None:
                    cleaned.append(_RestPart(text="[screen/audio attachment]") if self.types is None else self.types.Part(text="[screen/audio attachment]"))
                else:
                    cleaned.append(p)
            msg.parts = cleaned

    def trim(self, limit: int) -> None:
        if len(self.history) <= limit:
            return
        self.history = self.history[-limit:]
        while self.history and not (
                self.history[0].role == "user"
                and any(p.text for p in self.history[0].parts or [])
                and not any(p.function_response for p in self.history[0].parts or [])):
            self.history.pop(0)

    def ping(self) -> str:
        if self.client is not None:
            r = self.client.models.generate_content(model=self.model, contents="Reply with the single word: ok")
            return (r.text or "").strip()[:40]
        url = f"{self.BASE_URL}/models/{self.model}:generateContent"
        r = _http_post(
            url,
            headers={"Content-Type": "application/json", "x-goog-api-key": self.api_key},
            json={"contents": [{"role": "user", "parts": [{"text": "Reply with the single word: ok"}]}],
                  "generationConfig": {"maxOutputTokens": 12}},
            timeout=15,
        )
        r.raise_for_status()
        cands = r.json().get("candidates") or []
        parts = (cands[0].get("content") or {}).get("parts") or [] if cands else []
        return "".join(p.get("text", "") for p in parts).strip()[:40]


# ------------------------------------------------------------------ OpenAI-compatible (Groq / DeepSeek / OpenRouter / Cerebras / Mistral / Custom)
class OpenAICompatProvider(Provider):
    """Streaming OpenAI-compatible REST provider using requests (zero extra dependencies)."""

    def __init__(self, name: str, api_key: str, model: str, base_url: str, max_tokens: int = 600,
                 extra_headers: dict[str, str] | None = None):
        self.name = name
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.max_tokens = max_tokens
        self.extra_headers = extra_headers or {}
        self.history: list[dict[str, Any]] = []

    def add_user(self, text: str) -> None:
        self.history.append({"role": "user", "content": text})

    def _headers(self) -> dict[str, str]:
        h = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        if self.name == "openrouter":
            h.setdefault("HTTP-Referer", "https://github.com/SAHAJCSE/skydive")
            h.setdefault("X-Title", "Anu Desktop Assistant")
        h.update(self.extra_headers)
        return h

    @staticmethod
    def _to_openai_tools(tool_schemas: list[dict]) -> list[dict]:
        return [
            {
                "type": "function",
                "function": {
                    "name": s["name"],
                    "description": s["description"],
                    "parameters": s["input_schema"],
                },
            }
            for s in tool_schemas
        ]

    def complete(self, system, tool_schemas, on_text, max_tokens: int | None = None) -> Turn:
        msgs = [{"role": "system", "content": system}] + self.history
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": msgs,
            "max_tokens": max_tokens or self.max_tokens,
            "stream": True,
        }
        if tool_schemas:
            payload["tools"] = self._to_openai_tools(tool_schemas)
            payload["tool_choice"] = "auto"

        url = f"{self.base_url}/chat/completions"
        text_buf = ""
        tc_acc: dict[int, dict[str, str]] = {}

        with _http_post(url, headers=self._headers(), json=payload, stream=True, timeout=45) as resp:
            if not resp.ok:
                from .memory import redact_secrets
                err_txt = redact_secrets(resp.text[:240])
                err = RuntimeError(f"{self.name} HTTP {resp.status_code}: {err_txt}")
                err.code = resp.status_code  # type: ignore[attr-defined]
                raise err
            total_bytes = 0
            for raw in resp.iter_lines(decode_unicode=True):
                if not raw or not raw.startswith("data:"):
                    continue
                total_bytes += len(raw)
                if total_bytes > 2_000_000:
                    break
                data_s = raw[5:].strip()
                if data_s == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_s)
                except json.JSONDecodeError:
                    continue
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                d_text = delta.get("content")
                if d_text:
                    text_buf += d_text
                    if on_text:
                        on_text(d_text)
                for tc in delta.get("tool_calls") or []:
                    idx = int(tc.get("index", 0))
                    slot = tc_acc.setdefault(idx, {"id": "", "name": "", "args": ""})
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["name"] += fn["name"]
                    if fn.get("arguments"):
                        slot["args"] += fn["arguments"]

        turn = Turn(text=text_buf)
        assistant_msg: dict[str, Any] = {"role": "assistant", "content": text_buf or ""}
        if tc_acc:
            oai_tcs = []
            for idx in sorted(tc_acc):
                slot = tc_acc[idx]
                cid = slot["id"] or f"call_{idx}"
                raw_args = slot["args"].strip() or "{}"
                try:
                    parsed = json.loads(raw_args)
                except json.JSONDecodeError:
                    parsed = {}
                turn.calls.append(ToolCall(cid, slot["name"], parsed if isinstance(parsed, dict) else {}))
                oai_tcs.append({
                    "id": cid,
                    "type": "function",
                    "function": {"name": slot["name"], "arguments": raw_args},
                })
            assistant_msg["tool_calls"] = oai_tcs
        self.history.append(assistant_msg)
        return turn

    def add_tool_results(self, results) -> None:
        for call, out, _is_err in results:
            self.history.append({
                "role": "tool",
                "tool_call_id": call.id,
                "content": out,
            })

    def add_attachments(self, attachments: list[tuple[bytes, str]]) -> None:
        if not attachments:
            return
        # Attach screenshot directly onto the latest user message when possible so vision models see it cleanly.
        parts: list[dict[str, Any]] = []
        if self.history and self.history[-1]["role"] == "user":
            prev = self.history[-1].get("content")
            if isinstance(prev, str):
                parts.append({"type": "text", "text": prev})
            elif isinstance(prev, list):
                parts.extend(prev)
            for data, mime in attachments:
                b64 = base64.b64encode(data).decode("ascii")
                parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
            self.history[-1]["content"] = parts
            return
        parts.append({"type": "text", "text": "Here is the captured screenshot:"})
        for data, mime in attachments:
            b64 = base64.b64encode(data).decode("ascii")
            parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
        self.history.append({"role": "user", "content": parts})

    def prune_ephemeral_media(self) -> None:
        """Strip base64 screenshot payloads from completed turns so RAM stays minimal."""
        for msg in self.history:
            content = msg.get("content")
            if isinstance(content, list):
                texts = [str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") == "text"]
                msg["content"] = "\n".join(t for t in texts if t).strip() or "[screenshot]"

    def trim(self, limit: int) -> None:
        if len(self.history) <= limit:
            return
        self.history = self.history[-limit:]
        while self.history and not (self.history[0]["role"] == "user" and isinstance(self.history[0].get("content"), str)):
            self.history.pop(0)

    def ping(self) -> str:
        r = _http_post(
            f"{self.base_url}/chat/completions",
            headers=self._headers(),
            json={"model": self.model, "messages": [{"role": "user", "content": "Reply with: ok"}], "max_tokens": 10},
            timeout=15,
        )
        r.raise_for_status()
        return (r.json()["choices"][0]["message"]["content"] or "").strip()[:40]


# ------------------------------------------------------------------ Claude (optional)
class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(self, api_key: str, model: str, max_tokens: int = 2048, client=None):
        if client is None:
            import anthropic
            client = anthropic.Anthropic(api_key=api_key)
        self.client, self.model, self.max_tokens = client, model, max_tokens
        self.history: list[dict] = []

    def add_user(self, text: str) -> None:
        self.history.append({"role": "user", "content": text})

    def complete(self, system, tool_schemas, on_text) -> Turn:
        with self.client.messages.stream(model=self.model, max_tokens=self.max_tokens, system=system,
                                         tools=tool_schemas, messages=self.history) as stream:
            for delta in stream.text_stream:
                if on_text:
                    on_text(delta)
            msg = stream.get_final_message()
        self.history.append({"role": "assistant", "content": msg.content})
        return Turn("".join(b.text for b in msg.content if b.type == "text"),
                    [ToolCall(b.id, b.name, dict(b.input)) for b in msg.content if b.type == "tool_use"])

    def add_tool_results(self, results) -> None:
        self.history.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": c.id, "content": out, "is_error": err} for c, out, err in results]})

    def trim(self, limit: int) -> None:
        if len(self.history) <= limit:
            return
        self.history = self.history[-limit:]
        while self.history and not (self.history[0]["role"] == "user" and isinstance(self.history[0]["content"], str)):
            self.history.pop(0)

    def ping(self) -> str:
        r = self.client.messages.create(model=self.model, max_tokens=16,
                                        messages=[{"role": "user", "content": "Reply with: ok"}])
        return "".join(b.text for b in r.content if b.type == "text")[:40]


def make_provider(settings, provider_name: str | None = None, model_override: str | None = None) -> Provider:
    name = (provider_name or settings.provider).lower().strip()
    if name == "gemini":
        if not settings.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY is missing. Add it in .env or Settings → APIs "
                               "(free key: https://aistudio.google.com/apikey).")
        return GeminiProvider(settings.gemini_api_key, model_override or settings.gemini_model, settings.max_tokens)

    if name == "ollama":
        meta = FREE_PROVIDERS["ollama"]
        base_url = getattr(settings, "ollama_base_url", "") or meta["base_url"]
        model = model_override or settings.get_model("ollama") or meta["default_model"]
        return OpenAICompatProvider("ollama", "ollama", model, base_url, settings.max_tokens)

    if name in ("groq", "deepseek", "openrouter", "cerebras", "mistral", "custom"):
        meta = FREE_PROVIDERS[name]
        api_key = settings.get_api_key(name)
        if not api_key:
            raise RuntimeError(f"{meta['env_key']} is missing. Get one at {meta['signup_url']}")
        base_url = settings.custom_base_url if name == "custom" else meta["base_url"]
        if not base_url:
            raise RuntimeError("CUSTOM_BASE_URL is missing in .env (e.g. https://api.together.xyz/v1).")
        if name == "custom":
            from urllib.parse import urlparse
            parsed = urlparse(base_url.strip())
            host = (parsed.hostname or "").lower()
            is_local = host in ("localhost", "127.0.0.1", "::1")
            if parsed.scheme != "https" and not (parsed.scheme == "http" and is_local):
                raise RuntimeError("CUSTOM_BASE_URL must use https:// (http:// is allowed only for localhost/127.0.0.1).")
            if not parsed.netloc:
                raise RuntimeError("CUSTOM_BASE_URL is invalid.")
        model = model_override or settings.get_model(name) or meta["default_model"]
        return OpenAICompatProvider(name, api_key, model, base_url, settings.max_tokens)

    if name == "anthropic":
        if not settings.anthropic_api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is missing in .env (SKYDIVE_PROVIDER=anthropic).")
        try:
            return AnthropicProvider(settings.anthropic_api_key, settings.anthropic_model, settings.max_tokens)
        except ImportError:
            raise RuntimeError("Package 'anthropic' is not installed. Run: pip install anthropic")
    raise RuntimeError(f"Unknown SKYDIVE_PROVIDER '{name}' (use gemini, groq, deepseek, openrouter, cerebras, mistral, custom, or anthropic)")
