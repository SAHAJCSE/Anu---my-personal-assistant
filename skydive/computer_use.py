"""ANU 2.0 Real-Time Computer-Use Engine.

Integrates:
- ScreenStream: adaptive MSS desktop frame sampler with change detection
- VisualPerception: active window & UIA control state summary
- WindowManager: fast Win32 window lookup, focus & launch-and-wait
- ActionExecutor: UIA -> Win32 -> Visual/OCR -> Coordinate execution + manual takeover guard
- ApprovalManager & TaskStateManager & ComputerUseEngine
"""
from __future__ import annotations

import ctypes
import hashlib
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from . import mouse_engine
from .telemetry import tracker

_IS_WIN = sys.platform.startswith("win")


@dataclass
class ScreenFrame:
    timestamp: float
    width: int
    height: int
    active_hwnd: int
    active_title: str
    frame_hash: str
    changed: bool
    png_bytes: bytes = b""


@dataclass
class TaskState:
    task_id: str
    goal: str
    status: str = "pending"  # pending | running | waiting_approval | completed | cancelled | failed
    current_step: str = ""
    cursor_active: bool = False
    manual_takeover: bool = False
    updated_at: float = field(default_factory=time.monotonic)


class TaskStateManager:
    """Thread-safe tracker for active desktop automation tasks and cursor state."""

    def __init__(self, on_change: Callable[[TaskState], None] | None = None):
        self._lock = threading.Lock()
        self._states: dict[str, TaskState] = {}
        self._active_id: str = ""
        self.on_change = on_change

    def start(self, task_id: str, goal: str, step: str = "") -> TaskState:
        st = TaskState(task_id=task_id, goal=goal, status="running", current_step=step)
        with self._lock:
            self._states[task_id] = st
            self._active_id = task_id
        self._notify(st)
        return st

    def update(self, task_id: str, *, status: str | None = None, step: str | None = None,
               cursor_active: bool | None = None, manual_takeover: bool | None = None) -> TaskState | None:
        with self._lock:
            st = self._states.get(task_id)
            if not st:
                return None
            if status is not None:
                st.status = status
            if step is not None:
                st.current_step = step
            if cursor_active is not None:
                st.cursor_active = cursor_active
            if manual_takeover is not None:
                st.manual_takeover = manual_takeover
            st.updated_at = time.monotonic()
        self._notify(st)
        return st

    def active(self) -> TaskState | None:
        with self._lock:
            return self._states.get(self._active_id)

    def _notify(self, st: TaskState) -> None:
        if self.on_change:
            try:
                self.on_change(st)
            except Exception:
                pass


class ApprovalManager:
    """Routes consequential desktop/WhatsApp/email actions through Gate or explicit confirmation."""

    def __init__(self, gate: Any = None):
        self.gate = gate

    def authorize(self, description: str, *, explicit_approved: bool = False) -> tuple[bool, str]:
        if explicit_approved:
            return True, "Approved explicitly."
        if self.gate is not None:
            try:
                ok = bool(self.gate.confirm(description))
                return ok, "Approved." if ok else "Denied by user."
            except Exception as e:
                return False, f"Approval error: {e}"
        return False, f"Authorization required: {description}"


class WindowManager:
    """Fast Windows window inspection, switching, and launch-and-wait."""

    def list_windows(self) -> list[dict[str, Any]]:
        if not _IS_WIN:
            return []
        from .tools.gui import _enum_windows
        return [{"hwnd": h, "title": t} for h, t in _enum_windows()]

    def find_window(self, query: str) -> tuple[int, str] | None:
        if not _IS_WIN:
            return None
        from .tools.gui import _find_window
        return _find_window(query)

    def focus_window(self, query_or_hwnd: str | int) -> tuple[bool, str]:
        if not _IS_WIN:
            return True, f"Focused {query_or_hwnd} (mock)."
        from .tools.gui import _force_foreground
        if isinstance(query_or_hwnd, int):
            _force_foreground(query_or_hwnd)
            return True, f"Focused window {query_or_hwnd}."
        hit = self.find_window(str(query_or_hwnd))
        if not hit:
            return False, f"Window '{query_or_hwnd}' not found."
        _force_foreground(hit[0])
        return True, f"Focused {hit[1]}."

    def wait_for_window(self, query: str, timeout_sec: float = 4.0,
                        cancel_ev: threading.Event | None = None) -> tuple[int, str] | None:
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            if cancel_ev and cancel_ev.is_set():
                return None
            hit = self.find_window(query)
            if hit:
                return hit
            time.sleep(0.12)
        return None


class ScreenStream:
    """Adaptive desktop frame sampler with lightweight change detection (no redundant full-res PNGs)."""

    def __init__(self, base_interval: float = 0.65, idle_interval: float = 1.6):
        self.base_interval = base_interval
        self.idle_interval = idle_interval
        self._lock = threading.Lock()
        self._latest: ScreenFrame | None = None
        self._last_hash = ""
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None

    def capture_once(self, include_png: bool = False) -> ScreenFrame:
        hwnd, title = 0, ""
        if _IS_WIN:
            try:
                hwnd = int(ctypes.windll.user32.GetForegroundWindow() or 0)
                buf = ctypes.create_unicode_buffer(256)
                ctypes.windll.user32.GetWindowTextW(hwnd, buf, 256)
                title = buf.value
            except Exception:
                pass
        w, h, raw_bytes, fhash = 0, 0, b"", f"{hwnd}:{title}"
        try:
            import mss
            with mss.mss() as sct:
                mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                shot = sct.grab(mon)
                w, h = shot.width, shot.height
                # Sample every 32nd byte for ultra-fast change detection (<2ms)
                sample = bytes(shot.rgb[::32])
                fhash = hashlib.blake2b(sample, digest_size=8).hexdigest()
                if include_png:
                    from PIL import Image
                    import io
                    img = Image.frombytes("RGB", shot.size, shot.rgb)
                    img.thumbnail((1280, 720))
                    buf_io = io.BytesIO()
                    img.save(buf_io, format="PNG", optimize=True)
                    raw_bytes = buf_io.getvalue()
        except Exception:
            pass
        changed = fhash != self._last_hash
        self._last_hash = fhash
        frame = ScreenFrame(
            timestamp=time.monotonic(),
            width=w,
            height=h,
            active_hwnd=hwnd,
            active_title=title,
            frame_hash=fhash,
            changed=changed,
            png_bytes=raw_bytes,
        )
        with self._lock:
            self._latest = frame
        return frame

    def latest(self) -> ScreenFrame | None:
        with self._lock:
            return self._latest

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="anu-screen-stream")
        self._thread.start()

    def stop(self) -> None:
        self._stop_ev.set()

    def _loop(self) -> None:
        unchanged_streak = 0
        while not self._stop_ev.is_set():
            fr = self.capture_once(include_png=False)
            unchanged_streak = 0 if fr.changed else min(6, unchanged_streak + 1)
            delay = self.base_interval if unchanged_streak < 2 else self.idle_interval
            self._stop_ev.wait(delay)


class VisualPerception:
    """Maintains latest screen state and fast UIA element summaries without unnecessary screenshots."""

    def __init__(self, stream: ScreenStream, windows: WindowManager):
        self.stream = stream
        self.windows = windows

    def snapshot_state(self, query: str = "", include_png: bool = False) -> dict[str, Any]:
        frame = self.stream.capture_once(include_png=include_png)
        controls: list[dict[str, Any]] = []
        if query:
            hits = mouse_engine.find_uia_elements(query, hwnd=frame.active_hwnd or None)
            controls = [
                {"name": h.name, "type": h.control_type, "x": h.x, "y": h.y, "score": h.score}
                for h in hits[:6]
            ]
        return {
            "active_hwnd": frame.active_hwnd,
            "active_title": frame.active_title,
            "changed": frame.changed,
            "controls": controls,
            "has_png": bool(frame.png_bytes),
        }


class ActionExecutor:
    """Executes UI actions following UIA -> Win32 -> Visual -> OCR -> Coordinate priority."""

    def __init__(self, windows: WindowManager, tasks: TaskStateManager):
        self.windows = windows
        self.tasks = tasks
        self._last_programmatic_pos: tuple[int, int] | None = None

    def check_manual_takeover(self, tolerance_px: int = 48) -> bool:
        if not _IS_WIN or self._last_programmatic_pos is None:
            return False
        cx, cy = mouse_engine.get_cursor_pos()
        lx, ly = self._last_programmatic_pos
        return abs(cx - lx) > tolerance_px or abs(cy - ly) > tolerance_px

    def execute_action(self, action: dict[str, Any], cancel_ev: threading.Event | None = None,
                       task_id: str = "") -> dict[str, Any]:
        if cancel_ev and cancel_ev.is_set():
            return {"ok": False, "error": "Cancelled."}
        if task_id and self.check_manual_takeover():
            self.tasks.update(task_id, status="cancelled", step="Paused: manual mouse control detected.", manual_takeover=True)
            return {"ok": False, "error": "Manual control detected; stopped automation.", "manual_takeover": True}

        kind = str(action.get("kind") or action.get("action") or "").lower()
        with tracker.measure(f"cu.exec.{kind or 'unknown'}"):
            if kind in ("click_element", "click_ui"):
                target = str(action.get("target") or action.get("name") or "")
                res = mouse_engine.click_ui_element(
                    target,
                    action=str(action.get("click_type") or "click"),
                    index=int(action.get("index") or 1),
                    hwnd=action.get("hwnd"),
                    cancel_ev=cancel_ev,
                )
                if res.get("ok") and "x" in res and "y" in res:
                    self._last_programmatic_pos = (int(res["x"]), int(res["y"]))
                return res

            if kind in ("click", "double_click", "right_click", "hover", "move"):
                x, y = int(action.get("x", 0)), int(action.get("y", 0))
                if kind == "move":
                    res = mouse_engine.move_cursor(x, y, cancel_ev=cancel_ev)
                elif kind == "hover":
                    res = mouse_engine.hover(x, y, cancel_ev=cancel_ev)
                elif kind == "double_click":
                    res = mouse_engine.click(x, y, button="left", clicks=2, cancel_ev=cancel_ev)
                elif kind == "right_click":
                    res = mouse_engine.click(x, y, button="right", clicks=1, cancel_ev=cancel_ev)
                else:
                    res = mouse_engine.click(x, y, button="left", clicks=1, cancel_ev=cancel_ev)
                if res.get("ok"):
                    self._last_programmatic_pos = (x, y)
                return res

            if kind == "scroll":
                direction = str(action.get("direction") or "down")
                amount = int(action.get("amount") or 4)
                return mouse_engine.scroll(direction, amount=amount, cancel_ev=cancel_ev)

            if kind == "type_text":
                text = str(action.get("text") or "")
                if _IS_WIN:
                    import pyautogui
                    pyautogui.write(text, interval=0.005)
                return {"ok": True, "typed": len(text)}

            if kind == "shortcut":
                keys = [str(k) for k in (action.get("keys") or []) if k]
                if _IS_WIN and keys:
                    import pyautogui
                    pyautogui.hotkey(*keys)
                return {"ok": True, "keys": keys}

            if kind == "switch_window":
                ok, msg = self.windows.focus_window(action.get("target") or "")
                return {"ok": ok, "message": msg}

            if kind == "drag_drop":
                sx, sy = int(action.get("x1", 0)), int(action.get("y1", 0))
                tx, ty = int(action.get("x2", 0)), int(action.get("y2", 0))
                if _IS_WIN:
                    import pyautogui
                    pyautogui.moveTo(sx, sy)
                    pyautogui.dragTo(tx, ty, duration=0.2, button="left")
                self._last_programmatic_pos = (tx, ty)
                return {"ok": True, "from": [sx, sy], "to": [tx, ty]}

        return {"ok": False, "error": f"Unknown action kind '{kind}'."}

    def execute_batch(self, actions: list[dict[str, Any]], cancel_ev: threading.Event | None = None,
                      task_id: str = "") -> list[dict[str, Any]]:
        self._last_programmatic_pos = None
        results: list[dict[str, Any]] = []
        for idx, act in enumerate(actions):
            if cancel_ev and cancel_ev.is_set():
                results.append({"ok": False, "error": "Cancelled.", "step": idx})
                break
            if task_id:
                self.tasks.update(task_id, step=act.get("label") or act.get("kind") or f"Step {idx + 1}", cursor_active=True)
            res = self.execute_action(act, cancel_ev=cancel_ev, task_id=task_id)
            results.append(res)
            if not res.get("ok"):
                break
        if task_id:
            self.tasks.update(task_id, cursor_active=False)
        return results


class ActionPlanner:
    """Plans lightweight multi-step UI batches deterministically before falling back to vision/LLM."""

    def plan_click_or_scroll(self, target: str) -> list[dict[str, Any]]:
        return [{"kind": "click_element", "target": target, "label": f"Click {target}"}]


class ComputerUseEngine:
    """Unified ANU 2.0 real-time desktop automation coordinator."""

    def __init__(self, gate: Any = None, on_state_change: Callable[[TaskState], None] | None = None):
        self.windows = WindowManager()
        self.stream = ScreenStream()
        self.perception = VisualPerception(self.stream, self.windows)
        self.tasks = TaskStateManager(on_change=on_state_change)
        self.executor = ActionExecutor(self.windows, self.tasks)
        self.planner = ActionPlanner()
        self.approvals = ApprovalManager(gate=gate)

    def run_actions(self, goal: str, actions: list[dict[str, Any]],
                    cancel_ev: threading.Event | None = None) -> dict[str, Any]:
        tid = f"cu-{int(time.monotonic() * 1000)}"
        self.tasks.start(tid, goal, step="Starting...")
        results = self.executor.execute_batch(actions, cancel_ev=cancel_ev, task_id=tid)
        ok = bool(results) and all(r.get("ok") for r in results)
        self.tasks.update(tid, status="completed" if ok else "failed", cursor_active=False)
        return {"ok": ok, "task_id": tid, "results": results}
