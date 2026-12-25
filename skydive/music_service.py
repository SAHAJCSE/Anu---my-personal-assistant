"""Zero-confirmation YouTube music service.

Searches YouTube via yt-dlp, picks the FIRST playable result (automatically trying
next results on failure), caches recent queries, and streams audio natively in the
background via PyAV + sounddevice (no browser popup, no confirmation dialogs).
Falls back to opening the direct watch URL in Brave only if audio streaming fails.
"""
from __future__ import annotations

import collections
import json
import re
import threading
import time
from typing import Any, Callable
from urllib.parse import quote_plus, urlparse

from .telemetry import tracker
from .tools.desktop import open_url_in_browser

_CACHE_TTL_SEC = 900.0  # 15 minutes
_MAX_CACHE = 40
_MAX_QUERY_LEN = 200
_ALLOWED_YT_HOSTS = {"www.youtube.com", "youtube.com", "m.youtube.com", "youtu.be", "music.youtube.com"}


def _is_safe_http_url(url: str) -> bool:
    p = urlparse((url or "").strip())
    return p.scheme in ("http", "https") and bool(p.netloc) and not any(c in url for c in ("\r", "\n"))


def _is_safe_youtube_url(url: str) -> bool:
    p = urlparse((url or "").strip())
    return p.scheme == "https" and (p.hostname or "").lower() in _ALLOWED_YT_HOSTS and not any(c in url for c in ("\r", "\n"))


class YouTubeMusicService:
    """Persistent background YouTube audio player with query cache & auto-fallback."""

    def __init__(self):
        self._lock = threading.Lock()
        self._cache: collections.OrderedDict[str, tuple[float, list[dict[str, str]]]] = collections.OrderedDict()
        self._gen = 0
        self._paused = False
        self._playing = False
        self._current_title = ""
        self._current_artist = ""
        self._current_url = ""
        self._last_results: list[dict[str, str]] = []
        self._result_idx = 0
        self._last_query = ""
        self._stop_ev = threading.Event()
        self._on_state: Callable[[str, str, bool], None] | None = None

    def set_state_callback(self, cb: Callable[[str, str, bool], None] | None) -> None:
        self._on_state = cb

    def _emit_state(self) -> None:
        if self._on_state:
            try:
                self._on_state(
                    self._current_title or "YouTube Music",
                    "Paused" if self._paused else (self._current_artist or "Playing"),
                    self._playing and not self._paused,
                )
            except Exception:
                pass

    def is_playing(self) -> bool:
        return self._playing

    def is_paused(self) -> bool:
        return self._paused

    def current_track(self) -> tuple[str, str, bool]:
        return self._current_title, self._current_artist, (self._playing and not self._paused)

    # ------------------------------------------------------------------ Search
    @staticmethod
    def _fast_yt_search(query: str, max_results: int = 4) -> list[dict[str, str]]:
        """Fast YouTube HTML search (~0.8-1.5s, zero yt_dlp startup overhead)."""
        import requests
        r = requests.get(
            "https://www.youtube.com/results",
            params={"search_query": query},
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
            timeout=6,
        )
        if not r.ok or not r.text:
            return []
        m = re.search(r"var\s+ytInitialData\s*=\s*(\{.*?\});\s*</script>", r.text, flags=re.S)
        if m:
            try:
                data = json.loads(m.group(1))
                out: list[dict[str, str]] = []
                stack: list[Any] = [data]
                while stack and len(out) < max_results:
                    cur = stack.pop()
                    if isinstance(cur, dict):
                        vr = cur.get("videoRenderer")
                        if isinstance(vr, dict) and vr.get("videoId"):
                            vid = str(vr["videoId"])
                            runs = ((vr.get("title") or {}).get("runs") or [{}])
                            title = str(runs[0].get("text") or "YouTube Video")
                            owner_runs = ((vr.get("ownerText") or {}).get("runs") or [{}])
                            channel = str(owner_runs[0].get("text") or "YouTube")
                            out.append({
                                "id": vid,
                                "title": title,
                                "channel": channel,
                                "watch_url": f"https://www.youtube.com/watch?v={vid}",
                            })
                            continue
                        stack.extend(reversed(list(cur.values())))
                    elif isinstance(cur, list):
                        stack.extend(reversed(cur))
                if out:
                    return out
            except Exception:
                pass
        # Lightweight regex fallback if ytInitialData layout changed
        vids: list[str] = []
        for vm in re.finditer(r'"videoId":"([A-Za-z0-9_-]{11})"', r.text):
            vid = vm.group(1)
            if vid not in vids:
                vids.append(vid)
            if len(vids) >= max_results:
                break
        return [
            {
                "id": vid,
                "title": query.title(),
                "channel": "YouTube",
                "watch_url": f"https://www.youtube.com/watch?v={vid}",
            }
            for vid in vids
        ]

    def search(self, query: str, max_results: int = 4, req_id: str = "") -> list[dict[str, str]]:
        key = " ".join(query.lower().split())
        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(key)
            if cached and (now - cached[0]) < _CACHE_TTL_SEC:
                self._cache.move_to_end(key)
                return list(cached[1])

        results: list[dict[str, str]] = []
        with tracker.measure("youtube.search", req_id=req_id, extra={"query": query[:60]}):
            try:
                results = self._fast_yt_search(query, max_results=max_results)
            except Exception:
                results = []
            if not results:
                try:
                    import yt_dlp
                    opts = {
                        "quiet": True,
                        "no_warnings": True,
                        "extract_flat": True,
                        "skip_download": True,
                        "default_search": f"ytsearch{max_results}",
                    }
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        info = ydl.extract_info(f"ytsearch{max_results}:{query}", download=False)
                        for entry in (info or {}).get("entries") or []:
                            if not entry:
                                continue
                            vid = entry.get("id")
                            url = entry.get("url") or (f"https://www.youtube.com/watch?v={vid}" if vid else "")
                            if vid and not url.startswith("http"):
                                url = f"https://www.youtube.com/watch?v={vid}"
                            if not url:
                                continue
                            results.append({
                                "id": str(vid or ""),
                                "title": str(entry.get("title") or "Unknown Title"),
                                "channel": str(entry.get("uploader") or entry.get("channel") or "YouTube"),
                                "watch_url": url,
                            })
                except Exception:
                    pass

        if results:
            with self._lock:
                self._cache[key] = (now, results)
                self._cache.move_to_end(key)
                while len(self._cache) > _MAX_CACHE:
                    self._cache.popitem(last=False)
        return results

    def _resolve_audio_url(self, watch_url: str, req_id: str = "") -> str | None:
        with tracker.measure("youtube.resolve_stream", req_id=req_id):
            import yt_dlp
            opts = {
                "quiet": True,
                "no_warnings": True,
                "format": "bestaudio/best",
                "noplaylist": True,
            }
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(watch_url, download=False)
                return (info or {}).get("url")

    @staticmethod
    def _open_or_navigate_youtube(url: str, default_browser: str = "brave", reuse_search_tab: bool = False) -> None:
        """Open URL in Brave, optionally reusing the newly opened YouTube search tab via Ctrl+L."""
        if reuse_search_tab:
            try:
                from .tools.gui import _find_window, _force_foreground
                import pyautogui
                import pyperclip
                hit = _find_window("YouTube")
                if hit:
                    _force_foreground(hit[0])
                    time.sleep(0.08)
                    old_clip = ""
                    try:
                        old_clip = pyperclip.paste()
                    except Exception:
                        pass
                    pyperclip.copy(url)
                    pyautogui.hotkey("ctrl", "l")
                    time.sleep(0.05)
                    pyautogui.hotkey("ctrl", "v")
                    pyautogui.press("enter")
                    if old_clip:
                        time.sleep(0.08)
                        try:
                            pyperclip.copy(old_clip)
                        except Exception:
                            pass
                    return
            except Exception:
                pass
        open_url_in_browser(url, default_browser)

    # ------------------------------------------------------------------ Playback
    def play_query(
        self,
        query: str,
        req_id: str = "",
        default_browser: str = "brave",
        on_status: Callable[[str], None] | None = None,
        cancel_ev: threading.Event | None = None,
        open_browser_process: bool = True,
        emit_state: bool = True,
    ) -> dict[str, Any]:
        """Show opening YouTube -> searching for song -> playing the top result in browser."""
        clean_q = (query or "").strip()[:_MAX_QUERY_LEN]
        if not clean_q:
            return {"ok": False, "error": "Empty music query."}

        def _say_step(msg: str) -> None:
            if on_status:
                try:
                    on_status(msg)
                except Exception:
                    pass

        search_tab_opened = False
        if open_browser_process:
            _say_step("Opening YouTube...")
            search_url = f"https://www.youtube.com/results?search_query={quote_plus(clean_q)}"
            try:
                open_url_in_browser(search_url, default_browser)
                search_tab_opened = True
            except Exception:
                pass

        if cancel_ev and cancel_ev.is_set():
            return {"ok": False, "error": "Cancelled."}

        _say_step(f"Searching YouTube for '{clean_q}'...")
        try:
            results = self.search(clean_q, max_results=4, req_id=req_id)
        except Exception as e:
            return {"ok": False, "error": f"YouTube search failed: {e}"}

        if cancel_ev and cancel_ev.is_set():
            return {"ok": False, "error": "Cancelled."}

        if not results:
            if search_tab_opened:
                return {
                    "ok": True,
                    "title": clean_q,
                    "channel": "YouTube",
                    "url": f"https://www.youtube.com/results?search_query={quote_plus(clean_q)}",
                    "mode": "browser_search",
                }
            return {"ok": False, "error": f"No playable YouTube results found for '{clean_q}'."}

        with self._lock:
            self._last_results = results
            self._last_query = clean_q
            self._result_idx = 0

        if open_browser_process:
            first = results[0]
            if not _is_safe_youtube_url(first["watch_url"]):
                return {"ok": False, "error": "Blocked unsafe YouTube playback URL."}
            _say_step(f"Playing '{first['title']}' on YouTube...")
            self._open_or_navigate_youtube(first["watch_url"], default_browser=default_browser, reuse_search_tab=search_tab_opened)
            with self._lock:
                self._current_title = first["title"]
                self._current_artist = first["channel"]
                self._current_url = first["watch_url"]
                self._playing = True
                self._paused = False
            if emit_state:
                self._emit_state()
            return {
                "ok": True,
                "title": first["title"],
                "channel": first["channel"],
                "url": first["watch_url"],
                "mode": "browser_youtube",
                "index": 0,
            }

        return self._start_from_index(0, req_id=req_id, default_browser=default_browser)

    def next_result(self, req_id: str = "", default_browser: str = "brave") -> dict[str, Any]:
        with self._lock:
            if not self._last_results:
                return {"ok": False, "error": "No queued YouTube results."}
            nxt = (self._result_idx + 1) % len(self._last_results)
        return self._start_from_index(nxt, req_id=req_id, default_browser=default_browser)

    def _start_from_index(self, start_idx: int, req_id: str = "", default_browser: str = "brave") -> dict[str, Any]:
        self.stop()
        with self._lock:
            results = list(self._last_results)
            self._gen += 1
            gen = self._gen
            self._stop_ev.clear()

        last_err = ""
        for idx in range(start_idx, len(results)):
            item = results[idx]
            try:
                if not _is_safe_youtube_url(item["watch_url"]):
                    continue
                stream_url = self._resolve_audio_url(item["watch_url"], req_id=req_id)
                if not stream_url or not _is_safe_http_url(stream_url):
                    continue
                with self._lock:
                    if gen != self._gen:
                        return {"ok": False, "error": "Playback cancelled."}
                    self._result_idx = idx
                    self._current_title = item["title"]
                    self._current_artist = item["channel"]
                    self._current_url = item["watch_url"]
                    self._playing = True
                    self._paused = False

                started = threading.Event()
                err_holder: list[str] = []
                t = threading.Thread(
                    target=self._stream_worker,
                    args=(gen, stream_url, started, err_holder, req_id),
                    daemon=True,
                    name="anu-yt-player",
                )
                t.start()
                if started.wait(timeout=3.5) and not err_holder:
                    self._emit_state()
                    return {
                        "ok": True,
                        "title": item["title"],
                        "channel": item["channel"],
                        "url": item["watch_url"],
                        "mode": "native_audio",
                        "index": idx,
                    }
                last_err = err_holder[0] if err_holder else "Audio stream timeout"
            except Exception as e:
                last_err = str(e)
                continue

        # Fallback: launch direct video watch URL (never search page) in Brave
        first = results[start_idx]
        if not _is_safe_youtube_url(first["watch_url"]):
            return {"ok": False, "error": f"Blocked unsafe playback URL: {last_err}"}
        try:
            open_url_in_browser(first["watch_url"], default_browser)
            with self._lock:
                self._current_title = first["title"]
                self._current_artist = f"{first['channel']} ({default_browser})"
                self._current_url = first["watch_url"]
                self._playing = True
                self._paused = False
            self._emit_state()
            return {
                "ok": True,
                "title": first["title"],
                "channel": first["channel"],
                "url": first["watch_url"],
                "mode": "browser_fallback",
                "note": f"Stream fallback ({last_err[:60]})",
            }
        except Exception as e:
            return {"ok": False, "error": f"Playback failed: {last_err or e}"}

    def _stream_worker(self, gen: int, stream_url: str, started: threading.Event,
                       err_holder: list[str], req_id: str) -> None:
        t0 = time.perf_counter_ns()
        try:
            import av
            import numpy as np
            import sounddevice as sd

            container = av.open(stream_url)
            audio_stream = next((s for s in container.streams if s.type == "audio"), None)
            if audio_stream is None:
                err_holder.append("No audio track in stream")
                started.set()
                return

            target_sr = 44100
            target_ch = 2
            resampler = av.AudioResampler(format="flt", layout="stereo", rate=target_sr)

            with sd.OutputStream(samplerate=target_sr, channels=target_ch, dtype="float32") as out:
                for frame in container.decode(audio_stream):
                    if gen != self._gen or self._stop_ev.is_set():
                        break
                    while self._paused and gen == self._gen and not self._stop_ev.is_set():
                        time.sleep(0.05)
                    if gen != self._gen or self._stop_ev.is_set():
                        break
                    for rf in resampler.resample(frame):
                        arr = rf.to_ndarray()
                        if arr.ndim == 2:
                            # planar or packed float
                            if arr.shape[0] == target_ch and arr.shape[1] != target_ch:
                                arr = arr.T
                        else:
                            arr = np.column_stack((arr, arr))
                        out.write(np.ascontiguousarray(arr, dtype="float32"))
                        if not started.is_set():
                            started.set()
                            tracker.record("youtube.player_start", (time.perf_counter_ns() - t0) / 1_000_000.0, req_id=req_id)
            container.close()
        except Exception as e:
            err_holder.append(f"{type(e).__name__}: {e}")
            started.set()
        finally:
            with self._lock:
                if gen == self._gen:
                    self._playing = False
                    self._paused = False
            self._emit_state()

    def pause_resume(self) -> dict[str, Any]:
        with self._lock:
            if not self._playing:
                return {"ok": False, "error": "Nothing is playing in Anu's YouTube player."}
            self._paused = not self._paused
            paused = self._paused
            title = self._current_title
        self._emit_state()
        return {"ok": True, "paused": paused, "title": title}

    def stop(self) -> None:
        with self._lock:
            self._gen += 1
            self._stop_ev.set()
            self._playing = False
            self._paused = False
        self._emit_state()


music_service = YouTubeMusicService()
