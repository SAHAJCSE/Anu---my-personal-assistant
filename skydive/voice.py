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
HINGLISH_PROMPT = "Hinglish conversation: Hindi and English mixed, written strictly in Roman script. Tech words in English."
ENGLISH_PROMPT = "Clear English conversation about desktop control, apps, YouTube, music, coding, and tasks."
STOP_WORDS = {"bye", "goodbye", "exit", "quit", "stop listening", "band karo", "bas"}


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
                     partial_interval: float = 0.9, device: int | None = None):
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
    block_sec = 0.08
    block = int(sr * block_sec)
    preroll = collections.deque(maxlen=5)  # ~0.4s pre-roll so first word is never clipped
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
            rms = float(np.sqrt(np.mean(mono ** 2)))
            if on_level:
                try:
                    on_level(rms)
                except Exception:
                    pass

            if not started and adaptive_thresh is None and len(ambient) < 3:
                ambient.append(rms)
                preroll.append(mono)
                if len(ambient) == 3:
                    floor = float(np.median(ambient))
                    adaptive_thresh = max(0.006, min(0.035, floor * 2.4))
                continue

            cur_thresh = adaptive_thresh if adaptive_thresh is not None else 0.010
            is_loud = rms > cur_thresh

            if not started:
                preroll.append(mono)
                if is_loud:
                    active_streak += 1
                    if active_streak >= 2 or rms > cur_thresh * 2.0:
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
                        on_partial_audio(audio_to_wav_bytes(snap16))
                    except Exception:
                        pass
                if quiet >= silence:
                    break

    if not chunks or active_frames < 3:
        return None
    audio = np.concatenate(chunks).astype("float32")
    return Listener._resample_to_16k(audio, sr)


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
    """Gapless multi-threaded TTS speaker with persistent event loop, retries, and SDL2 audio chaining."""

    def __init__(self, voice: str, pitch: str = "+0Hz", rate: str = "+0%", on_chunk=None):
        self.voice, self.pitch, self.rate, self.gen = voice, pitch, rate, 0
        self.on_chunk = on_chunk
        self.text_q: queue.Queue = queue.Queue()
        self.audio_q: queue.Queue = queue.Queue()
        self._synthesizing = False
        self._playing = False
        self._pygame = None
        self._channel = None
        try:
            import pygame
            pygame.mixer.init()
            self._pygame = pygame
            self._channel = pygame.mixer.Channel(0)
        except Exception:
            pass
        threading.Thread(target=self._synth_worker, daemon=True, name="skydive-tts-synth").start()
        threading.Thread(target=self._play_worker, daemon=True, name="skydive-tts-play").start()

    def say(self, text: str) -> None:
        cleaned = _clean_for_speech(text)
        if cleaned:
            self.text_q.put((self.gen, cleaned))

    def interrupt(self) -> None:
        self.gen += 1
        self._synthesizing = False
        self._playing = False
        for q in (self.text_q, self.audio_q):
            while True:
                try:
                    item = q.get_nowait()
                    if isinstance(item, tuple) and len(item) == 3 and isinstance(item[2], str) and os.path.exists(item[2]):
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
            time.sleep(0.025)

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

    async def _edge_save_with_retry(self, text: str, path: str) -> bool:
        import asyncio
        import edge_tts

        voices = [self.voice]
        if self.voice != "en-IN-NeerjaNeural":
            voices.append("en-IN-NeerjaNeural")
        for attempt in range(3):
            v = voices[min(attempt, len(voices) - 1)]
            try:
                await edge_tts.Communicate(text, v, rate=self.rate, pitch=self.pitch).save(path)
                if os.path.exists(path) and os.path.getsize(path) > 100:
                    return True
            except Exception:
                pass
            await asyncio.sleep(0.2 * (attempt + 1))
        return False

    def _synth_worker(self) -> None:
        import asyncio
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        while True:
            gen, text = self.text_q.get()
            self._synthesizing = True
            try:
                if gen != self.gen:
                    continue
                if self._pygame:
                    # Coalesce any extra queued chunks already waiting so Edge-TTS gets ONE continuous fluent call!
                    merged = [text]
                    while len(" ".join(merged)) < 260:
                        try:
                            n_gen, n_text = self.text_q.get_nowait()
                            self.text_q.task_done()
                            if n_gen == gen:
                                merged.append(n_text)
                        except queue.Empty:
                            break
                    full_text = " ".join(merged)
                    fd, path = tempfile.mkstemp(suffix=".mp3")
                    os.close(fd)
                    ok = loop.run_until_complete(self._edge_save_with_retry(full_text, path))
                    if ok and gen == self.gen:
                        self.audio_q.put((gen, full_text, path))
                    else:
                        if os.path.exists(path):
                            try:
                                os.remove(path)
                            except OSError:
                                pass
                        if not ok and gen == self.gen:
                            # Never drop speech silently: fall back to offline pyttsx3
                            self.audio_q.put((gen, full_text, None))
                else:
                    self.audio_q.put((gen, text, None))
            finally:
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
            gen, text, path = self.audio_q.get()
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
                    # Wait only while current clip finishes, then start immediately with zero load/unload gap
                    while self._channel.get_busy() and gen == self.gen:
                        time.sleep(0.015)
                    if gen == self.gen:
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
            # First sentence flushes fast so audio starts immediately after a task finishes
            min_len = 10 if self._emitted == 0 else 28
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
        # CPU int8 with fast model loading; auto-uses cached model if present.
        self.model_size = model_size
        self.model = WhisperModel(model_size, device="cpu", compute_type="int8")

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
        # Lock Whisper strictly to English/Roman script so no random 3rd language or Devanagari appears.
        prompt = ENGLISH_PROMPT if (lang_mode or "").lower() == "english" else HINGLISH_PROMPT
        segs, _ = self.model.transcribe(
            audio,
            language="en",
            initial_prompt=prompt,
            vad_filter=False,
            beam_size=1,
            condition_on_previous_text=False,
        )
        text = " ".join(s.text.strip() for s in segs).strip()
        if text.lower().strip(" .!?,") in ("", "you", "thank you", "thanks for watching"):
            return ""
        return text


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
