"""Voice layer (optional). STT: faster-whisper. TTS: edge-tts (+pygame) or pyttsx3.
Wake word: openwakeword if installed, else press Enter. Barge-in: speak over SKYDIVE to interrupt.
Use headphones - speakers make SKYDIVE hear itself. Confirmations always stay on the keyboard."""
from __future__ import annotations

import os
import queue
import re
import tempfile
import threading
import time

SAMPLE_RATE = 16000
HINGLISH_PROMPT = (
    "Hinglish conversation in Roman script with English tech and app names: "
    "Open Chrome, Spotify, VS Code, Notepad, GFG, CodeChef, Codeforces, YouTube, "
    "volume, brightness, Wi-Fi, Bluetooth, close tab, next tab, sleep laptop, lock screen."
)
HINDI_PROMPT = (
    "साफ हिंदी बातचीत और डेस्कटॉप कमांड: क्रोम खोलो, स्पॉटिफाई, वॉल्यूम, ब्राइटनेस, वाई-फाई, टैब बंद करो।"
)
ENGLISH_PROMPT = (
    "Clear English commands for desktop control: Open Chrome, Spotify, VS Code, Notepad, "
    "GFG, CodeChef, Codeforces, YouTube, volume, brightness, Wi-Fi, close tab, sleep laptop."
)
STOP_WORDS = {"bye", "goodbye", "exit", "quit", "stop listening", "band karo", "bas"}


def denoise_audio(audio, noise_sample=None, sample_rate: int = SAMPLE_RATE,
                  strength: float = 1.25, floor_ratio: float = 0.14):
    """Fast NumPy spectral noise cancellation + voice-band (100Hz-7500Hz) filter.

    Aggressively suppresses fan hum, AC rumble, and steady background noise while
    keeping human voice crisp and clear (zero external dependencies).
    """
    import numpy as np
    x = np.asarray(audio, dtype="float32")
    if x.size < 512:
        return x
    # Remove DC offset
    x = x - float(np.mean(x))

    n_fft = 512
    hop = 256
    win = np.hanning(n_fft).astype("float32")

    def _stft_mag(sig):
        if sig.size < n_fft:
            sig = np.pad(sig, (0, n_fft - sig.size))
        n_frames = 1 + (sig.size - n_fft) // hop
        idx = np.arange(n_fft)[None, :] + np.arange(n_frames)[:, None] * hop
        frames = sig[idx] * win[None, :]
        return np.fft.rfft(frames, axis=1)

    orig_len = x.size
    pad_len = (hop - (x.size - n_fft) % hop) % hop
    if pad_len:
        x_pad = np.pad(x, (0, pad_len))
    else:
        x_pad = x

    spec = _stft_mag(x_pad)
    mag = np.abs(spec)
    phase = np.angle(spec)

    # Estimate per-bin noise profile from captured ambient noise or quietest 15% frames
    if noise_sample is not None and len(noise_sample) >= 256:
        ns = np.asarray(noise_sample, dtype="float32")
        ns = ns - float(np.mean(ns))
        noise_mag = np.mean(np.abs(_stft_mag(ns)), axis=0)
    else:
        frame_energy = np.mean(mag ** 2, axis=1)
        k = max(1, int(len(frame_energy) * 0.15))
        quiet_idx = np.argsort(frame_energy)[:k]
        noise_mag = np.mean(mag[quiet_idx], axis=0)

    # Voice-band filter: attenuate low-frequency rumble (<100 Hz) & high-freq hiss (>7500 Hz)
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / max(8000, int(sample_rate)))
    hp_mask = np.where(freqs < 100.0, 0.08, np.where(freqs > 7500.0, 0.25, 1.0)).astype("float32")

    # Soft Wiener-style spectral subtraction
    clean_mag = np.maximum(mag - strength * noise_mag[None, :], floor_ratio * mag) * hp_mask[None, :]
    clean_spec = clean_mag * np.exp(1j * phase)
    frames_out = np.fft.irfft(clean_spec, n=n_fft, axis=1).astype("float32") * win[None, :]

    out = np.zeros(x_pad.size, dtype="float32")
    w_sum = np.zeros(x_pad.size, dtype="float32")
    win_sq = win ** 2
    for i in range(frames_out.shape[0]):
        s = i * hop
        out[s : s + n_fft] += frames_out[i]
        w_sum[s : s + n_fft] += win_sq
    out = out / np.maximum(w_sum, 1e-6)
    return out[:orig_len].astype("float32")


def normalize_speech_audio(audio, target_peak: float = 0.70, max_gain: float = 15.0):
    """Boost quiet microphone recordings to a healthy level without amplifying pure silence."""
    import numpy as np
    arr = np.asarray(audio, dtype="float32")
    if arr.size == 0:
        return arr
    peak = float(np.max(np.abs(arr)))
    if peak < 0.002:
        return arr
    gain = min(max_gain, target_peak / peak)
    if gain > 1.05:
        arr = np.clip(arr * gain, -1.0, 1.0)
    return arr.astype("float32")


def audio_to_wav_bytes(audio, sample_rate: int = SAMPLE_RATE) -> bytes:
    """Convert mono float32 numpy audio (-1..1) to 16-bit PCM WAV bytes."""
    import io
    import wave
    import numpy as np
    pcm = np.clip(audio, -1.0, 1.0)
    pcm16 = (pcm * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


def record_utterance(wait_start: float = 2.0, silence: float = 0.5, max_seconds: float = 10.0,
                     threshold: float | None = None, stop_ev: threading.Event | None = None,
                     on_level=None, on_speech_start=None, on_partial_audio=None,
                     partial_interval: float = 0.9, device: int | None = None,
                     noise_cancel: bool = True):
    """Capture one spoken utterance from the mic without loading Whisper.

    Fires `on_speech_start()` immediately on speech onset (to snapshot the exact active browser
    window/tab before the user switches tabs) and `on_partial_audio(wav_bytes)` every
    `partial_interval` seconds while speaking for live STT captions.
    """
    import collections
    import numpy as np
    import sounddevice as sd

    try:
        dev = sd.query_devices(device=device, kind="input") if device is not None else sd.query_devices(kind="input")
        sr = int(dev.get("default_samplerate") or SAMPLE_RATE)
    except Exception:
        sr = SAMPLE_RATE
    from .audio_level import AudioLevelTracker
    block_sec = 0.020  # 20 ms low-latency frames (50 Hz real-time bar sync)
    block = int(sr * block_sec)
    preroll = collections.deque(maxlen=20)  # ~0.40s pre-roll so first syllable is never clipped
    noise_chunks = collections.deque(maxlen=20)
    level_tracker = AudioLevelTracker(bars=28, sample_rate=sr) if on_level else None
    chunks = []
    ambient = []
    started = False
    active_streak = 0
    active_frames = 0
    quiet = 0.0
    t0 = time.time()
    last_partial_t = 0.0
    adaptive_thresh = threshold

    try:
        stream = sd.InputStream(device=device, samplerate=sr, channels=1, dtype="float32", blocksize=block)
    except Exception:
        sr = SAMPLE_RATE
        block = int(sr * block_sec)
        stream = sd.InputStream(device=device, samplerate=sr, channels=1, dtype="float32", blocksize=block)

    with stream as st:
        while time.time() - t0 < max_seconds:
            if stop_ev and stop_ev.is_set():
                return None
            data, _ = st.read(block)
            mono = data[:, 0].copy()
            mono = mono - float(np.mean(mono))
            rms = float(np.sqrt(np.mean(mono ** 2)))
            if on_level and level_tracker is not None:
                try:
                    on_level(level_tracker.analyze(mono, sample_rate=sr))
                except Exception:
                    pass

            if not started and adaptive_thresh is None and len(ambient) < 2:
                ambient.append(rms)
                preroll.append(mono)
                noise_chunks.append(mono)
                if len(ambient) == 2:
                    floor = float(np.median(ambient))
                    adaptive_thresh = max(0.0020, min(0.015, floor * 1.9))
                continue

            cur_thresh = adaptive_thresh if adaptive_thresh is not None else 0.0040
            is_loud = rms > cur_thresh

            if not started:
                preroll.append(mono)
                if not is_loud:
                    noise_chunks.append(mono)
                if is_loud:
                    active_streak += 1
                    if active_streak >= 2 or rms > cur_thresh * 1.8:
                        started = True
                        chunks.extend(preroll)
                        active_frames = active_streak
                        quiet = 0.0
                        last_partial_t = time.time()
                        if on_speech_start:
                            try:
                                on_speech_start()
                            except Exception:
                                pass
                else:
                    active_streak = 0
                if not started and time.time() - t0 > wait_start:
                    return None
            else:
                chunks.append(mono)
                if is_loud:
                    active_frames += 1
                    quiet = 0.0
                else:
                    quiet += block_sec
                now = time.time()
                if on_partial_audio and (now - last_partial_t >= partial_interval) and active_frames >= 4:
                    last_partial_t = now
                    try:
                        snap = np.concatenate(chunks).astype("float32")
                        snap16 = Listener._resample_to_16k(snap, sr)
                        if noise_cancel:
                            ns16 = Listener._resample_to_16k(np.concatenate(noise_chunks).astype("float32"), sr) if noise_chunks else None
                            snap16 = denoise_audio(snap16, noise_sample=ns16, sample_rate=SAMPLE_RATE)
                        snap16 = normalize_speech_audio(snap16)
                        on_partial_audio(audio_to_wav_bytes(snap16))
                    except Exception:
                        pass
                if quiet >= silence:
                    break

    if not chunks or active_frames < 3:
        return None
    audio = np.concatenate(chunks).astype("float32")
    audio16 = Listener._resample_to_16k(audio, sr)
    if noise_cancel:
        ns16 = Listener._resample_to_16k(np.concatenate(noise_chunks).astype("float32"), sr) if noise_chunks else None
        audio16 = denoise_audio(audio16, noise_sample=ns16, sample_rate=SAMPLE_RATE)
    return normalize_speech_audio(audio16)


def list_input_devices() -> list[tuple[int | None, str]]:
    """Return available microphone input devices as (index, label)."""
    out: list[tuple[int | None, str]] = [(None, "Default Microphone")]
    try:
        import sounddevice as sd
        seen: set[str] = set()
        for i, d in enumerate(sd.query_devices()):
            if d.get("max_input_channels", 0) > 0:
                name = str(d.get("name", f"Mic {i}")).strip()
                if name not in seen and "stereo mix" not in name.lower() and "pc speaker" not in name.lower():
                    seen.add(name)
                    out.append((i, name))
    except Exception:
        pass
    return out


def check_mic_permission(device: int | None = None) -> tuple[str, str]:
    """Probe microphone availability and OS permission state.

    Returns (status, detail) where status is 'granted', 'denied', or 'unavailable'.
    """
    try:
        import sounddevice as sd
        devs = sd.query_devices()
        has_input = any(d.get("max_input_channels", 0) > 0 for d in devs)
        if not has_input:
            return "unavailable", "No microphone input device detected. Text input remains active."
        try:
            dev = sd.query_devices(device=device, kind="input") if device is not None else sd.query_devices(kind="input")
            sr = int(dev.get("default_samplerate") or SAMPLE_RATE)
        except Exception:
            sr = SAMPLE_RATE
        try:
            with sd.InputStream(device=device, samplerate=sr, channels=1, dtype="float32", blocksize=512):
                pass
            return "granted", "Microphone ready."
        except Exception as e:
            msg = str(e).lower()
            if any(k in msg for k in ("access", "denied", "permission", "privacy", "not allowed", "unanticipated host error")):
                return "denied", "Microphone access is denied. Enable it in Windows Settings → Privacy → Microphone."
            return "unavailable", f"Microphone unavailable: {str(e)[:80]}"
    except Exception as e:
        return "unavailable", f"Audio system unavailable: {str(e)[:80]}"


def play_chime(kind: str = "start") -> None:
    """Play a soft subtle chime asynchronously so mic/UI never block."""
    def _play():
        try:
            import numpy as np
            import sounddevice as sd
            sr = 22050
            t = np.linspace(0, 0.08, int(sr * 0.08), False)
            f1, f2 = (660.0, 880.0) if kind == "start" else (520.0, 390.0)
            tone = np.concatenate([
                0.06 * np.sin(2 * np.pi * f1 * t) * np.hanning(len(t)),
                0.06 * np.sin(2 * np.pi * f2 * t) * np.hanning(len(t)),
            ]).astype("float32")
            sd.play(tone, sr)
        except Exception:
            pass
    threading.Thread(target=_play, daemon=True, name="anu-chime").start()


class Speaker:
    """Gapless multi-threaded dual-engine TTS (Edge Neural TTS + Gemini v1beta TTS) with instant switching.

    Supports:
    - Edge-TTS voices (e.g. 'hi-IN-SwaraNeural', 'en-IN-NeerjaExpressiveNeural', 'en-US-AvaMultilingualNeural')
      with independent native rate (+0%..+100%), pitch (-12Hz..+16Hz), and volume control.
    - Gemini v1beta TTS voices prefixed with 'gemini:' (verified: 'gemini:Aoede', 'gemini:Kore',
      'gemini:Zephyr', 'gemini:Vindemiatrix') with automatic Edge-TTS fallback on 429/offline.
    """

    def __init__(self, voice: str, pitch: str = "+0Hz", rate: str = "+0%", volume: float = 1.0,
                 gemini_api_key: str = "", on_chunk=None):
        self.voice = voice
        self.pitch = pitch
        self.rate = rate
        self.volume = max(0.0, min(1.0, float(volume)))
        self.gemini_api_key = gemini_api_key
        self.gen = 0
        self.on_chunk = on_chunk
        self.text_q: queue.Queue = queue.Queue()
        self.audio_q: queue.Queue = queue.Queue()
        self._seq = 0
        self._next_enqueue_seq = 0
        self._ready_slots: dict[int, tuple] = {}
        self._order_lock = threading.Lock()
        self._synthesizing = False
        self._playing = False
        self._pygame = None
        self._channel = None
        self._gemini_client = None
        self._gemini_tts_cooldown_until = 0.0
        try:
            import pygame
            pygame.mixer.init()
            self._pygame = pygame
            self._channel = pygame.mixer.Channel(0)
            self._channel.set_volume(self.volume)
        except Exception:
            pass
        for i in range(2):
            threading.Thread(target=self._synth_worker, daemon=True, name=f"skydive-tts-synth-{i}").start()
        threading.Thread(target=self._play_worker, daemon=True, name="skydive-tts-play").start()

    def set_volume(self, volume: float) -> None:
        self.volume = max(0.0, min(1.0, float(volume)))
        if self._channel:
            try:
                self._channel.set_volume(self.volume)
            except Exception:
                pass

    def preview(self, text: str, voice: str, pitch: str | None = None,
                rate: str | None = None, volume: float | None = None) -> None:
        """Preview a specific voice immediately without permanently changing saved settings."""
        self.interrupt()
        cleaned = _clean_for_speech(text)
        if not cleaned:
            return
        seq = self._seq
        self._seq += 1
        self.text_q.put((
            self.gen,
            cleaned,
            {
                "voice": voice,
                "pitch": pitch if pitch is not None else self.pitch,
                "rate": rate if rate is not None else self.rate,
                "volume": volume if volume is not None else self.volume,
            },
            seq,
        ))

    def say(self, text: str) -> None:
        cleaned = _clean_for_speech(text)
        if cleaned:
            with self._order_lock:
                seq = self._seq
                self._seq += 1
            self.text_q.put((self.gen, cleaned, None, seq))

    def interrupt(self) -> None:
        self.gen += 1
        with self._order_lock:
            self._next_enqueue_seq = self._seq
            for slot in self._ready_slots.values():
                if len(slot) >= 3 and isinstance(slot[2], str) and os.path.exists(slot[2]):
                    try:
                        os.remove(slot[2])
                    except OSError:
                        pass
            self._ready_slots.clear()
        self._synthesizing = False
        self._playing = False
        for q in (self.text_q, self.audio_q):
            while True:
                try:
                    item = q.get_nowait()
                    if isinstance(item, tuple) and len(item) >= 3 and isinstance(item[2], str) and os.path.exists(item[2]):
                        try:
                            os.remove(item[2])
                        except OSError:
                            pass
                    q.task_done()
                except queue.Empty:
                    break
        if self._channel:
            try:
                self._channel.stop()
            except Exception:
                pass
        elif self._pygame:
            try:
                self._pygame.mixer.music.stop()
            except Exception:
                pass

    def wait(self) -> None:
        self.text_q.join()
        self.audio_q.join()
        while self._playing or (self._channel and self._channel.get_busy()):
            time.sleep(0.012)

    def is_speaking(self) -> bool:
        try:
            ch_busy = bool(self._channel and self._channel.get_busy())
        except Exception:
            ch_busy = False
        return (
            self._synthesizing
            or self._playing
            or ch_busy
            or not self.text_q.empty()
            or not self.audio_q.empty()
        )

    def _get_gemini_tts_client(self):
        if self._gemini_client is not None:
            return self._gemini_client
        key = self.gemini_api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY", "")
        if not key:
            return None
        try:
            from google import genai
            self._gemini_client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})
            return self._gemini_client
        except Exception:
            return None

    def _gemini_tts_save_wav(self, text: str, voice_name: str, path: str, rate: str) -> bool:
        """Synthesize natural Hinglish/Hindi speech via Gemini v1beta TTS (24kHz PCM -> WAV)."""
        import wave
        client = self._get_gemini_tts_client()
        if client is None:
            return False
        try:
            pct = int(rate.strip().replace("%", "").replace("+", ""))
        except Exception:
            pct = 0
        if pct >= 75:
            pace = "fast and lively (around 2x conversational speed, still crystal clear)"
        elif pct >= 40:
            pace = "brisk, upbeat conversational pace"
        elif pct >= 15:
            pace = "slightly brisk, natural pace"
        else:
            pace = "normal relaxed conversational pace"
        try:
            from google.genai import types
            prompt = (
                f"Speak the following text naturally in a soft, warm, realistic, caring feminine voice "
                f"with smooth Indian Hindi-English (Hinglish) switching and {pace}. "
                f"Output ONLY the spoken words:\n{text}"
            )
            r = client.models.generate_content(
                model="gemini-2.5-flash-preview-tts",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_modalities=["AUDIO"],
                    speech_config=types.SpeechConfig(
                        voice_config=types.VoiceConfig(
                            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice_name)
                        )
                    ),
                ),
            )
            parts = r.candidates[0].content.parts if r.candidates and r.candidates[0].content else []
            pcm = b"".join(p.inline_data.data for p in parts if p.inline_data and p.inline_data.data)
            if len(pcm) < 200:
                return False
            with wave.open(path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(24000)
                wf.writeframes(pcm)
            return True
        except Exception:
            return False

    async def _edge_save_with_retry(self, text: str, path: str, voice: str | None = None,
                                    rate: str | None = None, pitch: str | None = None) -> bool:
        import asyncio
        import edge_tts

        use_voice = voice or self.voice
        if use_voice.startswith("gemini:"):
            use_voice = "en-IN-NeerjaExpressiveNeural"
        use_rate = rate if rate is not None else self.rate
        use_pitch = pitch if pitch is not None else self.pitch

        voices = [use_voice]
        if use_voice != "en-IN-NeerjaNeural":
            voices.append("en-IN-NeerjaNeural")
        for attempt, v in enumerate(voices):
            try:
                await edge_tts.Communicate(text, v, rate=use_rate, pitch=use_pitch).save(path)
                if os.path.exists(path) and os.path.getsize(path) > 100:
                    return True
            except Exception:
                pass
            if attempt + 1 < len(voices):
                await asyncio.sleep(0.05)
        return False

    def _submit_ordered_audio(self, seq: int, payload: tuple | None) -> None:
        with self._order_lock:
            if payload is not None:
                self._ready_slots[seq] = payload
            else:
                self._ready_slots[seq] = ()
            while self._next_enqueue_seq in self._ready_slots:
                item = self._ready_slots.pop(self._next_enqueue_seq)
                self._next_enqueue_seq += 1
                if item and item[0] == self.gen:
                    self.audio_q.put(item)
                elif item and len(item) >= 3 and isinstance(item[2], str) and os.path.exists(item[2]):
                    try:
                        os.remove(item[2])
                    except OSError:
                        pass

    def _synth_worker(self) -> None:
        import asyncio
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        while True:
            item = self.text_q.get()
            if len(item) == 4:
                gen, text, ov, seq = item
            elif len(item) == 3:
                gen, text, ov = item
                seq = -1
            else:
                gen, text = item
                ov, seq = None, -1
            self._synthesizing = True
            payload: tuple | None = None
            try:
                if gen != self.gen:
                    continue
                if self._pygame:
                    merged = [text]
                    if ov is None:
                        while len(" ".join(merged)) < 260:
                            try:
                                nxt = self.text_q.get_nowait()
                                self.text_q.task_done()
                                n_gen, n_text = nxt[0], nxt[1]
                                n_seq = nxt[3] if len(nxt) == 4 else -1
                                if n_seq >= 0:
                                    with self._order_lock:
                                        self._ready_slots[n_seq] = ()
                                if n_gen == gen:
                                    merged.append(n_text)
                            except queue.Empty:
                                break
                    full_text = " ".join(merged)
                    use_voice = (ov["voice"] if ov else self.voice) or "en-IN-NeerjaExpressiveNeural"
                    use_rate = ov["rate"] if ov else self.rate
                    use_pitch = ov["pitch"] if ov else self.pitch
                    use_vol = ov["volume"] if ov else self.volume

                    ok = False
                    path = ""
                    if use_voice.startswith("gemini:") and time.monotonic() >= self._gemini_tts_cooldown_until:
                        g_name = use_voice.split(":", 1)[1].strip()
                        fd, path = tempfile.mkstemp(suffix=".wav")
                        os.close(fd)
                        ok = self._gemini_tts_save_wav(full_text, g_name, path, rate=use_rate)
                        if not ok:
                            self._gemini_tts_cooldown_until = time.monotonic() + 120.0
                            if os.path.exists(path):
                                try:
                                    os.remove(path)
                                except OSError:
                                    pass

                    if not ok:
                        fd, path = tempfile.mkstemp(suffix=".mp3")
                        os.close(fd)
                        edge_v = "en-IN-NeerjaExpressiveNeural" if use_voice.startswith("gemini:") else use_voice
                        ok = loop.run_until_complete(
                            self._edge_save_with_retry(full_text, path, voice=edge_v, rate=use_rate, pitch=use_pitch)
                        )

                    if ok and gen == self.gen:
                        payload = (gen, full_text, path, use_vol)
                    else:
                        if path and os.path.exists(path):
                            try:
                                os.remove(path)
                            except OSError:
                                pass
                        if not ok and gen == self.gen:
                            payload = (gen, full_text, None, use_vol)
                else:
                    payload = (gen, text, None, self.volume)
            finally:
                if seq >= 0:
                    self._submit_ordered_audio(seq, payload)
                elif payload is not None:
                    self.audio_q.put(payload)
                if self.text_q.empty():
                    self._synthesizing = False
                self.text_q.task_done()

    def _rate_to_pyttsx3(self) -> int:
        try:
            pct = int(self.rate.strip().replace("%", "").replace("+", ""))
        except Exception:
            pct = 100
        return max(140, min(380, int(round(180 * (1.0 + pct / 100.0)))))

    def _play_worker(self) -> None:
        while True:
            item = self.audio_q.get()
            if len(item) == 4:
                gen, text, path, vol = item
            else:
                gen, text, path = item
                vol = self.volume
            self._playing = True
            try:
                if gen != self.gen:
                    continue
                if self._pygame and path and self._channel:
                    snd = self._pygame.mixer.Sound(path)
                    dur = max(0.4, float(snd.get_length()))
                    if self.on_chunk:
                        try:
                            self.on_chunk(text, dur)
                        except Exception:
                            pass
                    while self._channel.get_busy() and gen == self.gen:
                        time.sleep(0.015)
                    if gen == self.gen:
                        self._channel.set_volume(max(0.0, min(1.0, float(vol))))
                        self._channel.play(snd)
                        while self._channel.get_busy() and gen == self.gen:
                            time.sleep(0.02)
                else:
                    if self.on_chunk:
                        try:
                            self.on_chunk(text, max(0.6, len(text.split()) * 0.30))
                        except Exception:
                            pass
                    import pyttsx3
                    eng = pyttsx3.init()
                    for v in eng.getProperty("voices") or []:
                        if any(k in (v.name or "").lower() for k in ("zira", "hazel", "eva", "female", "girl")):
                            eng.setProperty("voice", v.id)
                            break
                    eng.setProperty("rate", self._rate_to_pyttsx3())
                    eng.say(text)
                    eng.runAndWait()
            except Exception as e:
                print(f"[tts play error: {e}]")
            finally:
                if path and os.path.exists(path):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
                if self.audio_q.empty():
                    self._playing = False
                self.audio_q.task_done()


def _clean_for_speech(text: str) -> str:
    text = re.sub(r"[*_`#]", "", text)
    text = re.sub(r"[\U00010000-\U0010ffff\u2600-\u27bf]", "", text)
    text = re.sub(r"\s*([,;:])\s*", r"\1 ", text)
    cleaned = re.sub(r"\s+", " ", text).strip()
    return cleaned if any(ch.isalnum() for ch in cleaned) else ""


class SentenceChunker:
    """Groups streamed deltas into natural, fluent speech chunks (never tiny 2-word gaps)."""
    END = re.compile(r"(.+?[.!?।\n])(\s|$)", re.S)

    def __init__(self, speak):
        self.buf, self.speak, self._emitted = "", speak, 0

    def feed(self, delta: str) -> None:
        self.buf += delta
        while True:
            m = self.END.match(self.buf)
            if not m:
                return
            piece = m.group(1)
            rest = self.buf[m.end():]
            cleaned = _clean_for_speech(piece)
            if not cleaned:
                self.buf = rest
                continue
            # First sentence flushes fast so audio starts immediately; subsequent chunks merge short clauses
            min_len = 18 if self._emitted == 0 else 65
            if len(cleaned) < min_len and not rest.strip():
                return
            if len(cleaned) < min_len and rest.strip():
                m2 = self.END.match(rest)
                if m2:
                    piece = piece + " " + m2.group(1)
                    rest = rest[m2.end():]
                    cleaned = _clean_for_speech(piece)
                else:
                    return
            if cleaned:
                self.speak(cleaned)
                self._emitted += 1
            self.buf = rest

    def flush(self) -> None:
        cleaned = _clean_for_speech(self.buf)
        if cleaned:
            self.speak(cleaned)
        self.buf = ""


class Listener:
    def __init__(self, model_size: str):
        from faster_whisper import WhisperModel
        # CPU int8 with fast multi-threaded loading; auto-uses cached model if present.
        self.model_size = model_size
        cpu_threads = max(2, min(4, (os.cpu_count() or 4)))
        self.model = WhisperModel(model_size, device="cpu", compute_type="int8", cpu_threads=cpu_threads)

    @staticmethod
    def _resample_to_16k(audio, src_rate: int):
        import numpy as np
        if src_rate == SAMPLE_RATE or len(audio) == 0:
            return audio.astype("float32")
        dst_len = max(1, int(round(len(audio) * SAMPLE_RATE / src_rate)))
        x_old = np.linspace(0.0, 1.0, num=len(audio), endpoint=False)
        x_new = np.linspace(0.0, 1.0, num=dst_len, endpoint=False)
        return np.interp(x_new, x_old, audio).astype("float32")

    def record(self, wait_start: float = 6.0, silence: float = 0.65, max_seconds: float = 18.0,
               threshold: float | None = None, stop_ev: threading.Event | None = None,
               on_level=None, device: int | None = None):
        return record_utterance(
            wait_start=wait_start,
            silence=silence,
            max_seconds=max_seconds,
            threshold=threshold,
            stop_ev=stop_ev,
            on_level=on_level,
            device=device,
        )

    def transcribe(self, audio, lang_mode: str = "hinglish") -> str:
        mode = (lang_mode or "hinglish").lower()
        if mode == "hindi":
            whisper_lang = "hi"
            prompt = HINDI_PROMPT
        elif mode == "english":
            whisper_lang = "en"
            prompt = ENGLISH_PROMPT
        elif mode == "auto":
            whisper_lang = None
            prompt = None
        else:
            # Auto-detect spoken language (Hindi, English, Hinglish, etc.) instead of forcing English
            whisper_lang = None
            prompt = HINGLISH_PROMPT
        norm_audio = normalize_speech_audio(audio)
        segs, info = self.model.transcribe(
            norm_audio,
            language=whisper_lang,
            initial_prompt=prompt,
            vad_filter=False,
            beam_size=2,
            best_of=1,
            no_speech_threshold=0.75,
            log_prob_threshold=-1.2,
            condition_on_previous_text=False,
        )
        self.last_detected_language = getattr(info, "language", None)
        text = " ".join(s.text.strip() for s in segs).strip()
        if text.lower().strip(" .!?,") in ("", "you", "thank you", "thanks for watching"):
            return ""
        return text


_GROQ_STT_BLOCKED_UNTIL: float = 0.0
_GROQ_STT_KEY: str = ""


def is_groq_stt_available(api_key: str) -> bool:
    return bool(api_key) and not (api_key == _GROQ_STT_KEY and time.monotonic() < _GROQ_STT_BLOCKED_UNTIL)


def transcribe_groq_whisper(
    wav_bytes: bytes,
    api_key: str,
    lang_mode: str = "hinglish",
    timeout: float = 8.0,
) -> str:
    """Ultra-fast cloud STT via Groq Whisper Turbo (~150-300ms, 0 MB local RAM)."""
    global _GROQ_STT_BLOCKED_UNTIL, _GROQ_STT_KEY
    if not is_groq_stt_available(api_key) or not wav_bytes:
        return ""
    from .providers import _http_post

    mode = (lang_mode or "hinglish").lower()
    data: dict[str, str] = {
        "model": "whisper-large-v3-turbo",
        "response_format": "json",
        "temperature": "0",
    }
    if mode == "hindi":
        data["language"] = "hi"
        data["prompt"] = HINDI_PROMPT
    elif mode == "english":
        data["language"] = "en"
        data["prompt"] = ENGLISH_PROMPT
    else:
        data["prompt"] = HINGLISH_PROMPT

    resp = _http_post(
        "https://api.groq.com/openai/v1/audio/transcriptions",
        headers={"Authorization": f"Bearer {api_key}", "User-Agent": "AnuDesktop/2.0"},
        files={"file": ("audio.wav", wav_bytes, "audio/wav")},
        data=data,
        timeout=timeout,
    )
    if resp.status_code in (401, 403):
        _GROQ_STT_KEY = api_key
        _GROQ_STT_BLOCKED_UNTIL = time.monotonic() + 1800.0
        return ""
    if not resp.ok:
        return ""
    txt = str(resp.json().get("text") or "").strip()
    if txt.lower().strip(" .!?,") in ("", "you", "thank you", "thanks for watching"):
        return ""
    return txt


def transcribe_gemini_rest(
    wav_bytes: bytes,
    api_key: str,
    model: str = "gemini-3.5-transcribe",
    lang_mode: str = "hinglish",
    partial: bool = False,
    timeout: float = 10.0,
) -> str:
    """Fast direct REST audio transcription via Gemini without importing google-genai."""
    if not api_key or not wav_bytes:
        return ""
    import base64
    from .providers import _http_post

    mode = (lang_mode or "hinglish").lower()
    if mode == "hindi":
        lang_note = "Hindi (Devanagari script)"
    elif mode == "english":
        lang_note = "English"
    else:
        lang_note = "natural Hinglish in Roman Latin letters or English (NEVER use Devanagari script)"
    if partial:
        prompt_txt = (
            f"Auto-detect the spoken language and transcribe this partial speech snippet in {lang_note}. "
            "Output ONLY the spoken words, no quotes."
        )
        max_tok = 36
    else:
        prompt_txt = (
            f"Transcribe ONLY clear human speech directed at the assistant in {lang_note}. "
            "If there is silence, fan/room noise, breathing, coughing, clicks, background chatter, or no clear words, "
            "reply EXACTLY: NO_SPEECH. Never guess or repeat previous requests."
        )
        max_tok = 64

    payload = {
        "contents": [{
            "role": "user",
            "parts": [
                {"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(wav_bytes).decode("ascii")}},
                {"text": prompt_txt},
            ],
        }],
        "generationConfig": {"maxOutputTokens": max_tok, "temperature": 0.0},
    }
    headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}
    primary = "gemini-transcribe-1" if mode == "english" else "gemini-3.5-transcribe"
    candidates = [primary]
    fallback_mdl = model or "gemini-3.5-flash-lite"
    if fallback_mdl not in candidates:
        candidates.append(fallback_mdl)
    for candidate in candidates:
        resp = _http_post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{candidate}:generateContent",
            headers=headers,
            json=payload,
            timeout=timeout,
        )
        if resp.status_code in (400, 404, 429, 503) and candidate != candidates[-1]:
            continue
        if not resp.ok:
            return ""
        cands = resp.json().get("candidates") or []
        parts = (cands[0].get("content") or {}).get("parts") or [] if cands else []
        return "".join(p.get("text", "") for p in parts).strip().strip("\"'")
    return ""


def wait_for_wake(wake_word: str) -> None:
    try:
        import numpy as np
        import sounddevice as sd
        from openwakeword.model import Model
        oww = Model(wakeword_models=[wake_word], inference_framework="onnx")
    except Exception:
        input("\n[Enter] to talk to SKYDIVE (wake word unavailable)... ")
        return
    print(f"👂 Say '{wake_word.replace('_', ' ')}' ...")
    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=1280) as st:
        while True:
            data, _ = st.read(1280)
            scores = oww.predict(np.squeeze(data))
            if max(scores.values()) > 0.5:
                return


class BargeIn:
    """While SKYDIVE speaks, watch the mic; sustained loud speech interrupts playback."""

    def __init__(self, speaker: Speaker, threshold: float = 0.05):
        self.speaker, self.threshold = speaker, threshold
        self._stop = threading.Event()
        self.triggered = False

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name="skydive-bargein").start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        try:
            import numpy as np
            import sounddevice as sd
            loud = 0
            with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=1600) as st:
                while not self._stop.is_set():
                    data, _ = st.read(1600)
                    loud = loud + 1 if float(np.sqrt(np.mean(data ** 2))) > self.threshold else 0
                    if loud >= 4:  # ~0.4s of speech
                        self.triggered = True
                        self.speaker.interrupt()
                        return
        except Exception:
            pass


def run_voice(agent, settings) -> None:
    speaker = Speaker(settings.tts_voice, pitch=settings.tts_pitch, rate=settings.tts_rate)
    listener = Listener(settings.whisper_model)
    speaker.say("SKYDIVE online. Bolo, kya karna hai?")
    while True:
        try:
            wait_for_wake(settings.wake_word)
            speaker.interrupt()
            while True:
                print("🎙  listening...")
                audio = listener.record()
                if audio is None:
                    break
                text = listener.transcribe(audio)
                if not text:
                    continue
                print(f"you ▸ {text}")
                if text.lower().strip(" .!") in STOP_WORDS:
                    speaker.say("Theek hai, bulana jab zarurat ho."); speaker.wait()
                    break
                chunker = SentenceChunker(speaker.say)
                barge = BargeIn(speaker) if settings.barge_in else None
                if barge:
                    barge.start()
                print("SKYDIVE ▸ ", end="", flush=True)
                agent.chat(text, on_text=lambda d: (print(d, end="", flush=True), chunker.feed(d)),
                           on_tool=lambda n, a: print(f"\n  ⚙ {n}", flush=True))
                chunker.flush(); print()
                speaker.wait()
                if barge:
                    barge.stop()
        except KeyboardInterrupt:
            speaker.interrupt(); print("\nVoice mode off."); return
