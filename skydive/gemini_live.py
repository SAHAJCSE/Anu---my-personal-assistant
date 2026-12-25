"""Gemini Live native bidirectional voice-to-voice session (audio + vision + tools).

Runs completely on-demand inside its own background asyncio + audio thread so idle
startup RAM and <2s launch speed remain unaffected when Live mode is off.
"""
from __future__ import annotations

import asyncio
from collections import deque
import queue
import sys
import threading
import time
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from .context import Context


GEMINI_LIVE_MODELS: list[str] = [
    "gemini-4-live",
    "gemini-3.8-live",
    "gemini-3.1-flash-live-preview",
    "gemini-2.5-flash-native-audio-latest",
]

GEMINI_LIVE_VOICES: list[tuple[str, str]] = [
    ("Aoede · Warm Hinglish & Natural", "Aoede"),
    ("Kore · Soft Calm Female", "Kore"),
    ("Zephyr · Bright Friendly", "Zephyr"),
    ("Puck · Energetic Conversational", "Puck"),
    ("Charon · Smooth Steady Male", "Charon"),
    ("Fenrir · Expressive Male", "Fenrir"),
    ("Leda · Gentle Warm", "Leda"),
    ("Orus · Crisp Confident Male", "Orus"),
]

_LIVE_INPUT_SR = 16000
_LIVE_OUTPUT_SR = 24000
_IN_CHUNK_SAMPLES = 640   # 40ms @ 16kHz
_OUT_CHUNK_SAMPLES = 480  # 20ms @ 24kHz


def capture_live_screen_jpeg(max_width: int = 1280, quality: int = 58) -> bytes | None:
    """Capture a lightweight primary-monitor JPEG for Gemini Live screen & click awareness."""
    try:
        import io
        import mss
        from PIL import Image
        from .tools import gui as _gui

        _gui._ensure_dpi_aware()
        with mss.MSS() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            shot = sct.grab(mon)
            img = Image.frombytes("RGB", shot.size, shot.rgb)
        vx, vy = int(mon.get("left", 0)), int(mon.get("top", 0))
        sw, sh = img.size
        if img.width > max_width:
            nh = max(1, int(round(img.height * max_width / img.width)))
            img = img.resize((max_width, nh), Image.Resampling.BILINEAR)
        _gui._LAST_SCREEN = (vx, vy, sw, sh, 1000, 1000)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        return buf.getvalue()
    except Exception:
        return None


def tool_schemas_to_genai(schemas: list[dict[str, Any]], types_mod) -> list[Any]:
    """Convert Anu JSON-schema tool definitions into Gemini FunctionDeclarations."""
    decls = []
    for s in schemas:
        decls.append(
            types_mod.FunctionDeclaration(
                name=s["name"],
                description=s.get("description", ""),
                parameters=s.get("input_schema") or {"type": "OBJECT", "properties": {}},
            )
        )
    return [types_mod.Tool(function_declarations=decls)] if decls else []


def _pcm_rms(pcm16_bytes: bytes) -> float:
    """Compute normalized RMS amplitude (0..1) of 16-bit little-endian PCM bytes."""
    if not pcm16_bytes or len(pcm16_bytes) < 4:
        return 0.0
    import numpy as np
    arr = np.frombuffer(pcm16_bytes, dtype=np.int16).astype(np.float32) / 32768.0
    return float(np.sqrt(np.mean(arr * arr)))


def _resample_pcm16(pcm16_bytes: bytes, src_rate: int, dst_rate: int = _LIVE_INPUT_SR) -> bytes:
    """Linearly resample mono 16-bit PCM bytes when mic hardware does not open at 16kHz."""
    if src_rate == dst_rate or not pcm16_bytes:
        return pcm16_bytes
    import numpy as np
    arr = np.frombuffer(pcm16_bytes, dtype=np.int16).astype(np.float32)
    if arr.size == 0:
        return b""
    dst_len = max(1, int(round(arr.size * dst_rate / src_rate)))
    x_old = np.linspace(0.0, 1.0, num=arr.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=dst_len, endpoint=False)
    res = np.clip(np.interp(x_new, x_old, arr), -32768.0, 32767.0).astype(np.int16)
    return res.tobytes()


def _scale_pcm16(pcm16_bytes: bytes, gain: float) -> bytes:
    if not pcm16_bytes or gain >= 0.99:
        return pcm16_bytes
    if gain <= 0.01:
        return b"\x00" * len(pcm16_bytes)
    import numpy as np
    arr = np.frombuffer(pcm16_bytes, dtype=np.int16).astype(np.float32) * gain
    return np.clip(arr, -32768.0, 32767.0).astype(np.int16).tobytes()


def _describe_action_brief(name: str, args: dict[str, Any] | None) -> tuple[str, str]:
    try:
        from .controller import describe_tool_action
        return describe_tool_action(name, args)
    except Exception:
        return f"Running {name}...", f"Working on {name.replace('_', ' ')}..."


class GeminiLiveSession:
    """Manages one bidirectional Gemini Live voice-to-voice session with tools & screen sharing."""

    def __init__(
        self,
        api_key: str,
        ctx: "Context | None" = None,
        model: str = "gemini-4-live",
        voice: str = "Aoede",
        volume: float = 1.0,
        barge_in: bool = True,
        see_screen: bool = True,
        mic_device: int | None = None,
        on_event: Callable[..., None] | None = None,
    ):
        self.api_key = (api_key or "").strip()
        self.ctx = ctx
        self.model = (model or GEMINI_LIVE_MODELS[0]).strip()
        self.voice = (voice or "Aoede").strip()
        self.volume = max(0.0, min(1.0, float(volume)))
        self.barge_in = bool(barge_in)
        self.see_screen = bool(see_screen)
        self.mic_device = mic_device
        self.on_event = on_event or (lambda *_a: None)

        self.mic_muted = False
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._in_q: asyncio.Queue[tuple[str, Any]] | None = None

        self._out_lock = threading.Lock()
        self._out_buf = bytearray()
        self._speaking = False
        self._last_out_ts = 0.0
        self._noise_floor = 0.008
        self._last_screen_ts = 0.0
        self._last_level_ts = 0.0
        self._screen_inflight = False

        self._in_stream = None
        self._out_stream = None
        self._out_sr = _LIVE_OUTPUT_SR
        self.active_model = self.model
        self._recent_open_calls: dict[tuple[str, str], float] = {}

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._thread_main, daemon=True, name="anu-gemini-live")
        self._thread.start()

    def stop(self) -> None:
        self._stop_ev.set()
        self.clear_playback()
        self._enqueue_async(("stop", None))

    def wait(self, timeout: float = 3.0) -> None:
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=timeout)

    def set_muted(self, muted: bool) -> None:
        self.mic_muted = bool(muted)
        if self.mic_muted:
            self._enqueue_async(("audio_end", None))

    def set_volume(self, volume: float) -> None:
        self.volume = max(0.0, min(1.0, float(volume)))

    def send_text(self, text: str) -> None:
        txt = (text or "").strip()
        if txt and not self._stop_ev.is_set():
            self.on_event("stt_final", txt)
            self._enqueue_async(("text", txt))

    def clear_playback(self) -> None:
        with self._out_lock:
            self._out_buf.clear()
            self._speaking = False

    def is_playing_audio(self) -> bool:
        with self._out_lock:
            return self._speaking or (time.monotonic() - self._last_out_ts < 0.22)

    def enqueue_playback(self, pcm24k: bytes) -> None:
        if not pcm24k or self._stop_ev.is_set():
            return
        pcm = _resample_pcm16(pcm24k, _LIVE_OUTPUT_SR, self._out_sr) if self._out_sr != _LIVE_OUTPUT_SR else pcm24k
        scaled = _scale_pcm16(pcm, self.volume)
        with self._out_lock:
            self._out_buf.extend(scaled)
            self._speaking = True
            self._last_out_ts = time.monotonic()

    def _enqueue_async(self, item: tuple[str, Any]) -> None:
        loop = self._loop
        q = self._in_q
        if loop is None or q is None or loop.is_closed():
            return

        def _put():
            try:
                if q.full():
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                q.put_nowait(item)
            except Exception:
                pass

        try:
            loop.call_soon_threadsafe(_put)
        except Exception:
            pass

    def _should_forward_mic_pcm(self, rms: float) -> bool:
        """Echo-safe barge-in gate so laptop speaker audio doesn't self-interrupt."""
        if self.mic_muted or self._stop_ev.is_set():
            return False
        if not self.is_playing_audio():
            # Update gentle ambient noise floor while assistant is quiet
            if rms < 0.05:
                self._noise_floor = 0.94 * self._noise_floor + 0.06 * rms
            return True
        if not self.barge_in:
            return False
        return rms >= max(0.055, self._noise_floor * 4.5)

    def _on_mic_frame(self, pcm16: bytes, src_rate: int = _LIVE_INPUT_SR) -> None:
        if self._stop_ev.is_set() or not pcm16:
            return
        if src_rate != _LIVE_INPUT_SR:
            pcm16 = _resample_pcm16(pcm16, src_rate, _LIVE_INPUT_SR)
            if not pcm16:
                return
        rms = _pcm_rms(pcm16)
        now = time.monotonic()
        if not self.mic_muted and (now - self._last_level_ts >= 0.032):
            self._last_level_ts = now
            self.on_event("level", min(1.0, rms * 10.0))

        if not self._should_forward_mic_pcm(rms):
            return

        self._enqueue_async(("audio", pcm16))
        if (
            self.see_screen
            and not self._screen_inflight
            and rms >= max(0.014, self._noise_floor * 2.2)
            and (now - self._last_screen_ts >= 3.2)
        ):
            self._screen_inflight = True
            self._last_screen_ts = now
            self._enqueue_async(("capture_screen", None))

    # ------------------------------------------------------------------ Audio streams
    def _open_audio_streams(self) -> None:
        import sounddevice as sd

        # Output stream: 24kHz mono int16 gapless ring-buffer callback
        def _out_cb(outdata, frames, _time_info, _status):
            need = frames * 2
            with self._out_lock:
                avail = len(self._out_buf)
                if avail >= need:
                    outdata[:] = self._out_buf[:need]
                    del self._out_buf[:need]
                    self._last_out_ts = time.monotonic()
                    self._speaking = len(self._out_buf) > 0
                elif avail > 0:
                    outdata[:avail] = self._out_buf
                    outdata[avail:] = b"\x00" * (need - avail)
                    self._out_buf.clear()
                    self._last_out_ts = time.monotonic()
                    self._speaking = False
                else:
                    outdata[:] = b"\x00" * need
                    self._speaking = False

        self._out_sr = _LIVE_OUTPUT_SR
        out_block = _OUT_CHUNK_SAMPLES
        try:
            sd.check_output_settings(samplerate=_LIVE_OUTPUT_SR, channels=1, dtype="int16")
        except Exception:
            try:
                dev_out = sd.query_devices(kind="output")
                self._out_sr = int(dev_out.get("default_samplerate") or _LIVE_OUTPUT_SR)
            except Exception:
                self._out_sr = _LIVE_OUTPUT_SR
            out_block = max(256, int(round(self._out_sr * 0.02)))

        self._out_stream = sd.RawOutputStream(
            samplerate=self._out_sr,
            channels=1,
            dtype="int16",
            blocksize=out_block,
            callback=_out_cb,
        )
        self._out_stream.start()

        # Input stream: prefer 16kHz directly; fall back to device default + linear resample
        mic_sr = _LIVE_INPUT_SR
        in_block = _IN_CHUNK_SAMPLES
        try:
            sd.check_input_settings(device=self.mic_device, samplerate=_LIVE_INPUT_SR, channels=1, dtype="int16")
        except Exception:
            try:
                dev = sd.query_devices(device=self.mic_device, kind="input") if self.mic_device is not None else sd.query_devices(kind="input")
                mic_sr = int(dev.get("default_samplerate") or _LIVE_INPUT_SR)
            except Exception:
                mic_sr = _LIVE_INPUT_SR
            in_block = max(256, int(round(mic_sr * 0.04)))

        def _in_cb(indata, _frames, _time_info, _status):
            if not self._stop_ev.is_set():
                self._on_mic_frame(bytes(indata), src_rate=mic_sr)

        self._in_stream = sd.RawInputStream(
            device=self.mic_device,
            samplerate=mic_sr,
            channels=1,
            dtype="int16",
            blocksize=in_block,
            callback=_in_cb,
        )
        self._in_stream.start()

    def _close_audio_streams(self) -> None:
        for st in (self._in_stream, self._out_stream):
            if st is not None:
                try:
                    st.stop()
                except Exception:
                    pass
                try:
                    st.close()
                except Exception:
                    pass
        self._in_stream = None
        self._out_stream = None
        self.clear_playback()

    # ------------------------------------------------------------------ Live Session Coroutine
    def _build_live_config(self, types_mod):
        from . import tools
        from .prompts import BASE, build_system_prompt

        tools.load_all()
        live_tools = tool_schemas_to_genai(tools.schemas(), types_mod)
        if self.ctx is not None:
            sys_prompt = build_system_prompt(self.ctx, recap=None, user_query="live voice conversation", voice_mode=True)
        else:
            sys_prompt = BASE.format(
                assistant="Anu",
                name="Sahaj",
                language_rule="Natural Hinglish (Hindi + English) or English matching how the user speaks.",
                about="",
                stack="",
                github="",
                goals="",
                communication="Warm, natural, concise.",
            )
        return types_mod.LiveConnectConfig(
            response_modalities=["AUDIO"],
            speech_config=types_mod.SpeechConfig(
                voice_config=types_mod.VoiceConfig(
                    prebuilt_voice_config=types_mod.PrebuiltVoiceConfig(voice_name=self.voice)
                )
            ),
            input_audio_transcription=types_mod.AudioTranscriptionConfig(),
            output_audio_transcription=types_mod.AudioTranscriptionConfig(),
            context_window_compression=types_mod.ContextWindowCompressionConfig(
                sliding_window=types_mod.SlidingWindow()
            ),
            tools=live_tools,
            system_instruction=sys_prompt,
        )

    def _candidate_models(self) -> list[str]:
        out = [self.model] if self.model else []
        for m in GEMINI_LIVE_MODELS:
            if m not in out:
                out.append(m)
        return out

    async def _run_tool_calls(self, sess, function_calls, types_mod, loop: asyncio.AbstractEventLoop,
                              action_log: list[str] | None = None) -> None:
        from . import tools
        from .tools.desktop import normalize_app_key

        responses = []
        recent = getattr(self, "_recent_open_calls", None)
        if recent is None:
            recent = self._recent_open_calls = {}
        now = time.monotonic()
        for fc in function_calls:
            if self._stop_ev.is_set():
                return
            name = getattr(fc, "name", "") or ""
            args = dict(getattr(fc, "args", None) or {})
            fc_id = getattr(fc, "id", "") or ""
            dedup_key = None
            if name in ("open_site", "open_url", "open_app", "search_web", "integration_open_window"):
                if name == "open_app":
                    target_val = normalize_app_key(str(args.get("name") or ""))
                elif name == "search_web":
                    target_val = f"{str(args.get('site') or 'google').strip().lower()}:{str(args.get('query') or '').strip().lower()}"
                else:
                    target_val = str(args.get("name") or args.get("url") or args.get("service") or "").strip().lower()
                dedup_key = (name, target_val)
            if dedup_key and (now - recent.get(dedup_key, 0.0)) < 8.0:
                responses.append(types_mod.FunctionResponse(
                    id=fc_id,
                    name=name,
                    response={"result": f"Already opened {dedup_key[1]} — do not call again."},
                ))
                continue
            if dedup_key:
                recent[dedup_key] = now
            action_txt, cap_txt = _describe_action_brief(name, args)
            if action_log is not None:
                action_log.append(action_txt.rstrip("."))
            if name == "see_screen":
                self.on_event("scan_screen", "start", "ANU VISION · SCANNING")
            elif name == "click_at" and "x" in args and "y" in args:
                try:
                    from .tools import gui as _gui
                    sx, sy = _gui._map_coords(int(args["x"]), int(args["y"]))
                    self.on_event("scan_target", sx, sy, "TARGET LOCKED")
                except Exception:
                    pass
            self.on_event("live_status", action_txt, cap_txt)
            if self.ctx is not None:
                out = await loop.run_in_executor(None, tools.run, name, self.ctx, args)
                if getattr(self.ctx, "attachments", None):
                    for img_bytes, mime in list(self.ctx.attachments):
                        try:
                            await sess.send_realtime_input(
                                media=types_mod.Blob(data=img_bytes, mime_type=mime)
                            )
                        except Exception:
                            pass
                    self.ctx.attachments.clear()
            else:
                out = "ERROR: Tool context unavailable."
            responses.append(
                types_mod.FunctionResponse(
                    id=fc_id,
                    name=name,
                    response={"result": out},
                )
            )
        if responses and not self._stop_ev.is_set():
            await sess.send_tool_response(function_responses=responses)

    async def _sender_loop(self, sess, types_mod, loop: asyncio.AbstractEventLoop) -> None:
        assert self._in_q is not None
        while not self._stop_ev.is_set():
            kind, data = await self._in_q.get()
            if kind == "stop":
                return
            if kind == "audio" and data:
                await sess.send_realtime_input(
                    audio=types_mod.Blob(data=data, mime_type=f"audio/pcm;rate={_LIVE_INPUT_SR}")
                )
            elif kind == "audio_end":
                await sess.send_realtime_input(audio_stream_end=True)
            elif kind == "media" and data:
                await sess.send_realtime_input(
                    media=types_mod.Blob(data=data, mime_type="image/jpeg")
                )
            elif kind == "capture_screen":
                try:
                    jpg = await loop.run_in_executor(None, capture_live_screen_jpeg)
                    if jpg and not self._stop_ev.is_set():
                        await sess.send_realtime_input(
                            media=types_mod.Blob(data=jpg, mime_type="image/jpeg")
                        )
                finally:
                    self._screen_inflight = False
            elif kind == "text" and data:
                await sess.send_client_content(
                    turns=types_mod.Content(role="user", parts=[types_mod.Part(text=str(data))]),
                    turn_complete=True,
                )

    async def _receiver_loop(self, sess, types_mod, loop: asyncio.AbstractEventLoop) -> None:
        user_tr = ""
        anu_tr = ""
        turn_actions: list[str] = []
        user_flushed = False
        saw_tool_call = False
        spoke_in_turn = False
        while not self._stop_ev.is_set():
            got_any = False
            async for msg in sess.receive():
                got_any = True
                if self._stop_ev.is_set():
                    return

                tc = getattr(msg, "tool_call", None)
                fcs = getattr(tc, "function_calls", None) if tc else None
                if fcs:
                    saw_tool_call = True
                    spoke_in_turn = False
                    await self._run_tool_calls(sess, fcs, types_mod, loop, action_log=turn_actions)
                    continue

                sc = getattr(msg, "server_content", None)
                if not sc:
                    continue

                if getattr(sc, "interrupted", False):
                    self.clear_playback()
                    anu_tr = ""
                    user_tr = ""
                    turn_actions.clear()
                    user_flushed = False
                    saw_tool_call = False
                    spoke_in_turn = False
                    self.on_event("scan_screen", "stop_soft", "")
                    self.on_event("live_status", "Listening...", "")
                    continue

                it = getattr(sc, "input_transcription", None)
                it_txt = getattr(it, "text", "") if it else ""
                if it_txt:
                    user_tr += it_txt
                    if "screen" in user_tr.lower() or "feed" in user_tr.lower():
                        self.on_event("scan_screen", "start", "ANU VISION · SCANNING")
                    self.on_event("stt_partial", user_tr.strip())

                mt = getattr(sc, "model_turn", None)
                if mt and getattr(mt, "parts", None):
                    if not user_flushed and user_tr.strip():
                        user_flushed = True
                        self.on_event("stt_final", user_tr.strip())
                    for part in mt.parts:
                        inl = getattr(part, "inline_data", None)
                        if inl and getattr(inl, "data", None):
                            self.enqueue_playback(inl.data)
                            if not spoke_in_turn:
                                spoke_in_turn = True
                                self.on_event("live_status", f"Speaking · {self.active_model}", "")
                        ptxt = getattr(part, "text", None)
                        if (
                            ptxt
                            and not getattr(part, "thought", False)
                            and not str(ptxt).lstrip().startswith("**")
                            and not getattr(sc, "output_transcription", None)
                        ):
                            anu_tr += ptxt
                            self.on_event("live_caption", anu_tr.strip())

                ot = getattr(sc, "output_transcription", None)
                ot_txt = getattr(ot, "text", "") if ot else ""
                if ot_txt:
                    if not user_flushed and user_tr.strip():
                        user_flushed = True
                        self.on_event("stt_final", user_tr.strip())
                    anu_tr += ot_txt
                    self.on_event("live_caption", anu_tr.strip())

                if getattr(sc, "turn_complete", False):
                    tool_only_turn = saw_tool_call and not spoke_in_turn and not anu_tr.strip()
                    if not tool_only_turn and self.ctx is not None and getattr(self.ctx, "memory", None):
                        try:
                            if user_tr.strip():
                                self.ctx.memory.log_message("user", user_tr.strip())
                            if anu_tr.strip():
                                self.ctx.memory.log_message("assistant", anu_tr.strip())
                            if (user_tr.strip() or turn_actions or anu_tr.strip()) and hasattr(self.ctx.memory, "log_activity"):
                                self.ctx.memory.log_activity(
                                    user_tr.strip() or "[Gemini Live voice]",
                                    actions=list(turn_actions),
                                    reply_msg=anu_tr.strip(),
                                    status="completed",
                                    provider=self.active_model,
                                )
                        except Exception:
                            pass
                    if not tool_only_turn:
                        user_tr = ""
                        anu_tr = ""
                        turn_actions.clear()
                        user_flushed = False
                    saw_tool_call = False
                    spoke_in_turn = False
                    self.on_event("scan_screen", "stop_soft", "")
                    self.on_event("live_status", "Answering..." if tool_only_turn else "Listening...", "")

            if not got_any:
                await asyncio.sleep(0.02)

    async def _run_async(self) -> None:
        if not self.api_key:
            self.on_event("live_error", "Add your Gemini API key in Settings to use Gemini Live.")
            return

        from google import genai
        from google.genai import types

        loop = asyncio.get_running_loop()
        self._loop = loop
        self._in_q = asyncio.Queue(maxsize=96)

        client = genai.Client(api_key=self.api_key, http_options={"api_version": "v1beta"})
        cfg = self._build_live_config(types)

        last_err: Exception | None = None
        for mdl in self._candidate_models():
            if self._stop_ev.is_set():
                return
            try:
                self.active_model = mdl
                self.on_event("live_status", f"Connecting · {mdl}...", "")
                async with client.aio.live.connect(model=mdl, config=cfg) as sess:
                    self._open_audio_streams()
                    self.on_event("live_connected", mdl)
                    self.on_event("live_status", f"Live · {mdl}", "Speak naturally...")
                    if self.see_screen:
                        self._last_screen_ts = time.monotonic()
                        self._enqueue_async(("capture_screen", None))

                    send_t = asyncio.create_task(self._sender_loop(sess, types, loop))
                    recv_t = asyncio.create_task(self._receiver_loop(sess, types, loop))
                    try:
                        done, pending = await asyncio.wait(
                            [send_t, recv_t], return_when=asyncio.FIRST_COMPLETED
                        )
                        for p in pending:
                            p.cancel()
                        for d in done:
                            exc = d.exception()
                            if exc is not None and not self._stop_ev.is_set():
                                raise exc
                    finally:
                        self._close_audio_streams()
                    return
            except Exception as e:
                self._close_audio_streams()
                last_err = e
                if self._stop_ev.is_set():
                    return
                continue

        msg = str(last_err or "Could not connect to Gemini Live.")
        try:
            from .memory import redact_secrets
            msg = redact_secrets(msg)
        except Exception:
            pass
        self.on_event("live_error", f"Gemini Live unavailable: {msg[:120]}")

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._run_async())
        except Exception as e:
            if not self._stop_ev.is_set():
                self.on_event("live_error", f"Gemini Live error: {str(e)[:120]}")
        finally:
            self._close_audio_streams()
            try:
                pending = asyncio.all_tasks(loop)
                for t in pending:
                    t.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            loop.close()
            self._loop = None
            self._in_q = None
            self.on_event("live_ended", "")
