"""Windows OS power & shortcut operations (zero LLM, pure user32.keybd_event)."""
import ctypes
import time

_WIN, _CTRL, _SHIFT, _ALT = 0x5B, 0x11, 0x10, 0x12
_ESC, _TAB, _RIGHT, _LEFT, _PERIOD, _SPACE, _PRTSCR = 0x1B, 0x09, 0x27, 0x25, 0xBE, 0x20, 0x2C
_A, _D, _E, _N, _P, _R, _S, _U, _V, _X = 0x41, 0x44, 0x45, 0x4E, 0x50, 0x52, 0x53, 0x55, 0x56, 0x58
_UP = 0x0002


def _tap(*keys: int) -> None:
    user32 = ctypes.windll.user32
    for k in keys:
        user32.keybd_event(k, 0, 0, 0)
    for k in reversed(keys):
        user32.keybd_event(k, 0, _UP, 0)


def sleep_pc() -> None:
    """Win+X, then U, then S (Windows power menu Sleep)."""
    _tap(_WIN, _X)
    time.sleep(0.6)
    _tap(_U)
    time.sleep(0.3)
    _tap(_S)


def shutdown_pc() -> None:
    """Win+X, then U, then U (Windows power menu Shut down)."""
    _tap(_WIN, _X)
    time.sleep(0.6)
    _tap(_U)
    time.sleep(0.3)
    _tap(_U)


def lock_pc() -> None:
    ctypes.windll.user32.LockWorkStation()


_WIN_SHORTCUTS: dict[str, tuple[tuple[int, ...], str]] = {
    "task_manager": ((_CTRL, _SHIFT, _ESC), "Opened System Performance (Task Manager)."),
    "show_desktop": ((_WIN, _D), "Toggled Desktop."),
    "quick_settings": ((_WIN, _A), "Opened Quick Settings."),
    "notifications": ((_WIN, _N), "Opened Notifications."),
    "clipboard_history": ((_WIN, _V), "Opened Clipboard History."),
    "screenshot_snip": ((_WIN, _SHIFT, _S), "Opened Snipping Tool."),
    "screenshot_clipboard": ((_PRTSCR,), "Captured screenshot to clipboard."),
    "paste": ((_CTRL, _V), "Pasted from clipboard."),
    "camera_shutter": ((_SPACE,), "Clicked photo."),
    "run_dialog": ((_WIN, _R), "Opened Run dialog."),
    "windows_search": ((_WIN, _S), "Opened Windows Search."),
    "emoji_picker": ((_WIN, _PERIOD), "Opened Emoji Picker."),
    "project_screen": ((_WIN, _P), "Opened Project display menu."),
    "switch_window": ((_ALT, _TAB), "Switched window."),
    "next_desktop": ((_CTRL, _WIN, _RIGHT), "Switched to next virtual desktop."),
    "prev_desktop": ((_CTRL, _WIN, _LEFT), "Switched to previous virtual desktop."),
}


def run_win_shortcut(action: str) -> tuple[bool, str]:
    spec = _WIN_SHORTCUTS.get(action)
    if not spec:
        return False, f"Unknown Windows shortcut '{action}'."
    keys, msg = spec
    _tap(*keys)
    return True, msg
