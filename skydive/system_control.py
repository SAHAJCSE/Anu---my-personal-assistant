"""Exact Windows system controls: Master Volume (WASAPI/pycaw), Brightness (SBC/WMI),
Wi-Fi & Bluetooth radios (WinRT Windows.Devices.Radios.Radio), and Do Not Disturb (Registry/WNF).

Every operation checks/verifies the actual resulting system state and returns a truthful dict.
"""
from __future__ import annotations

import ctypes
import re
import subprocess
import sys
import winreg
from typing import Any

from .telemetry import tracker

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_TOAST_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Notifications\Settings"
_TOAST_VALUE = "NOC_GLOBAL_SETTING_TOASTS_ENABLED"
_WNF_QUIET_HOURS = (ctypes.c_uint32 * 2)(0xA3BF1C75, 0x0D83063E)


def _clamp(value: int | float) -> int:
    return max(0, min(100, int(round(value))))


# =====================================================================
# Master Volume (Windows Core Audio / WASAPI via pycaw)
# =====================================================================
def _with_endpoint(fn):
    if not sys.platform.startswith("win"):
        return {"ok": False, "error": "Volume control is only supported on Windows."}
    import comtypes
    from pycaw.pycaw import AudioUtilities

    comtypes.CoInitialize()
    try:
        devices = AudioUtilities.GetSpeakers()
        ep = getattr(devices, "EndpointVolume", None)
        if ep is None:
            from ctypes import POINTER, cast
            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import IAudioEndpointVolume
            iface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            ep = cast(iface, POINTER(IAudioEndpointVolume))
        return fn(ep)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    finally:
        try:
            comtypes.CoUninitialize()
        except Exception:
            pass


def get_volume(req_id: str = "") -> dict[str, Any]:
    with tracker.measure("system_api.get_volume", req_id=req_id):
        def _op(ep):
            level = _clamp(ep.GetMasterVolumeLevelScalar() * 100.0)
            muted = bool(ep.GetMute())
            return {"ok": True, "level": level, "muted": muted}
        return _with_endpoint(_op)


def set_volume(value: int, req_id: str = "") -> dict[str, Any]:
    target = _clamp(value)
    with tracker.measure("system_api.set_volume", req_id=req_id, extra={"target": target}):
        def _op(ep):
            before = _clamp(ep.GetMasterVolumeLevelScalar() * 100.0)
            ep.SetMasterVolumeLevelScalar(target / 100.0, None)
            if target > 0 and ep.GetMute():
                ep.SetMute(0, None)
            after = _clamp(ep.GetMasterVolumeLevelScalar() * 100.0)
            muted = bool(ep.GetMute())
            ok = abs(after - target) <= 2
            return {
                "ok": ok,
                "before": before,
                "target": target,
                "level": after,
                "muted": muted,
                "error": "" if ok else f"Expected {target}% but verified {after}%.",
            }
        return _with_endpoint(_op)


def increase_volume(amount: int = 10, req_id: str = "") -> dict[str, Any]:
    cur = get_volume(req_id=req_id)
    if not cur.get("ok"):
        return cur
    return set_volume(_clamp(cur["level"] + abs(int(amount))), req_id=req_id)


def decrease_volume(amount: int = 10, req_id: str = "") -> dict[str, Any]:
    cur = get_volume(req_id=req_id)
    if not cur.get("ok"):
        return cur
    return set_volume(_clamp(cur["level"] - abs(int(amount))), req_id=req_id)


def mute_volume(req_id: str = "") -> dict[str, Any]:
    with tracker.measure("system_api.mute_volume", req_id=req_id):
        def _op(ep):
            ep.SetMute(1, None)
            muted = bool(ep.GetMute())
            level = _clamp(ep.GetMasterVolumeLevelScalar() * 100.0)
            return {"ok": muted, "muted": muted, "level": level, "error": "" if muted else "Failed to mute."}
        return _with_endpoint(_op)


def unmute_volume(req_id: str = "") -> dict[str, Any]:
    with tracker.measure("system_api.unmute_volume", req_id=req_id):
        def _op(ep):
            ep.SetMute(0, None)
            muted = bool(ep.GetMute())
            level = _clamp(ep.GetMasterVolumeLevelScalar() * 100.0)
            return {"ok": not muted, "muted": muted, "level": level, "error": "" if not muted else "Failed to unmute."}
        return _with_endpoint(_op)


# =====================================================================
# Monitor Brightness (screen_brightness_control + WMI fallback)
# =====================================================================
def get_brightness(req_id: str = "") -> dict[str, Any]:
    if not sys.platform.startswith("win"):
        return {"ok": False, "error": "Brightness control is only supported on Windows."}
    with tracker.measure("system_api.get_brightness", req_id=req_id):
        try:
            import screen_brightness_control as sbc
            vals = sbc.get_brightness()
            if isinstance(vals, list):
                if not vals:
                    return {"ok": False, "error": "No controllable monitor found."}
                return {"ok": True, "level": _clamp(vals[0]), "monitors": [_clamp(v) for v in vals]}
            return {"ok": True, "level": _clamp(vals), "monitors": [_clamp(vals)]}
        except Exception:
            try:
                out = subprocess.check_output(
                    ["powershell", "-NoProfile", "-Command",
                     "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness"],
                    text=True, timeout=10, creationflags=_CREATE_NO_WINDOW,
                ).strip()
                if out:
                    val = _clamp(int(out.splitlines()[0].strip()))
                    return {"ok": True, "level": val, "monitors": [val]}
            except Exception as e:
                return {"ok": False, "error": f"Brightness unavailable: {e}"}
            return {"ok": False, "error": "Monitor brightness is not supported on this display."}


def set_brightness(value: int, req_id: str = "") -> dict[str, Any]:
    if not sys.platform.startswith("win"):
        return {"ok": False, "error": "Brightness control is only supported on Windows."}
    target = _clamp(value)
    with tracker.measure("system_api.set_brightness", req_id=req_id, extra={"target": target}):
        before_res = get_brightness(req_id=req_id)
        before = before_res.get("level") if before_res.get("ok") else None
        try:
            import screen_brightness_control as sbc
            sbc.set_brightness(target)
        except Exception:
            try:
                subprocess.check_call(
                    ["powershell", "-NoProfile", "-Command",
                     f"(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods).WmiSetBrightness(1, {target})"],
                    timeout=10, creationflags=_CREATE_NO_WINDOW,
                )
            except Exception as e:
                return {"ok": False, "error": f"Failed to set brightness: {e}"}
        after_res = get_brightness(req_id=req_id)
        if not after_res.get("ok"):
            return {"ok": False, "before": before, "target": target, "error": after_res.get("error", "Verification failed.")}
        after = after_res["level"]
        ok = abs(after - target) <= 3
        return {
            "ok": ok,
            "before": before,
            "target": target,
            "level": after,
            "monitors": after_res.get("monitors", [after]),
            "error": "" if ok else f"Expected {target}% but verified {after}%.",
        }


def increase_brightness(amount: int = 10, req_id: str = "") -> dict[str, Any]:
    cur = get_brightness(req_id=req_id)
    if not cur.get("ok"):
        return cur
    return set_brightness(_clamp(cur["level"] + abs(int(amount))), req_id=req_id)


def decrease_brightness(amount: int = 10, req_id: str = "") -> dict[str, Any]:
    cur = get_brightness(req_id=req_id)
    if not cur.get("ok"):
        return cur
    return set_brightness(_clamp(cur["level"] - abs(int(amount))), req_id=req_id)


# =====================================================================
# Wi-Fi & Bluetooth Radios (Native WinRT Windows.Devices.Radios.Radio)
# =====================================================================
_WINRT_RADIO_PREAMBLE = """
[Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
[Windows.Devices.Radios.RadioState,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await($op, $t) {
    $m = $asTask.MakeGenericMethod($t)
    $task = $m.Invoke($null, @($op))
    $task.Wait(-1) | Out-Null
    $task.Result
}
$radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
"""


_ALLOWED_RADIO_KINDS = {"WiFi", "Bluetooth"}


def _winrt_get_radio(kind: str) -> dict[str, Any]:
    if not sys.platform.startswith("win"):
        return {"ok": False, "error": f"{kind} radio control is only supported on Windows."}
    if kind not in _ALLOWED_RADIO_KINDS:
        return {"ok": False, "error": f"Unsupported radio kind '{kind}'."}
    ps = _WINRT_RADIO_PREAMBLE + f"""
$r = $radios | Where-Object {{ $_.Kind.ToString() -eq '{kind}' }} | Select-Object -First 1
if (-not $r) {{ Write-Output 'MISSING'; exit 0 }}
Write-Output "$($r.Name)|$($r.State)"
"""
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", ps],
            text=True, encoding="utf-8", errors="ignore", timeout=15,
            creationflags=_CREATE_NO_WINDOW,
        ).strip()
        if not out or out == "MISSING":
            return {"ok": False, "error": f"No {kind} radio found on this PC."}
        name, state = out.splitlines()[-1].split("|", 1)
        return {"ok": True, "name": name.strip(), "state": state.strip(), "on": state.strip().lower() == "on"}
    except Exception as e:
        return {"ok": False, "error": f"Failed to query {kind}: {e}"}


def _winrt_set_radio(kind: str, enabled: bool) -> dict[str, Any]:
    if not sys.platform.startswith("win"):
        return {"ok": False, "error": f"{kind} radio control is only supported on Windows."}
    if kind not in _ALLOWED_RADIO_KINDS:
        return {"ok": False, "error": f"Unsupported radio kind '{kind}'."}
    target_state = "On" if enabled else "Off"
    ps = _WINRT_RADIO_PREAMBLE + f"""
$access = Await ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus])
if ($access.ToString() -ne 'Allowed') {{ Write-Output "DENIED|$access"; exit 0 }}
$r = $radios | Where-Object {{ $_.Kind.ToString() -eq '{kind}' }} | Select-Object -First 1
if (-not $r) {{ Write-Output 'MISSING'; exit 0 }}
$before = $r.State.ToString()
if ($before -ne '{target_state}') {{
    $res = Await ($r.SetStateAsync([Windows.Devices.Radios.RadioState]::{target_state})) ([Windows.Devices.Radios.RadioAccessStatus])
    if ($res.ToString() -ne 'Allowed') {{ Write-Output "DENIED|$res"; exit 0 }}
    Start-Sleep -Milliseconds 350
}}
$radios2 = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
$r2 = $radios2 | Where-Object {{ $_.Kind.ToString() -eq '{kind}' }} | Select-Object -First 1
Write-Output "OK|$before|$($r2.State.ToString())"
"""
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", ps],
            text=True, encoding="utf-8", errors="ignore", timeout=20,
            creationflags=_CREATE_NO_WINDOW,
        ).strip()
        last = out.splitlines()[-1] if out else ""
        if last == "MISSING":
            return {"ok": False, "error": f"No {kind} radio found on this PC."}
        if last.startswith("DENIED|"):
            return {"ok": False, "error": f"Windows denied {kind} access ({last.split('|', 1)[1]})."}
        if last.startswith("OK|"):
            _, before, after = last.split("|", 2)
            ok = (after.lower() == target_state.lower())
            return {
                "ok": ok,
                "before": before,
                "target": target_state,
                "state": after,
                "on": after.lower() == "on",
                "error": "" if ok else f"Expected {kind} {target_state}, got {after}.",
            }
        return {"ok": False, "error": f"Unexpected {kind} response: {last}"}
    except Exception as e:
        return {"ok": False, "error": f"Failed to set {kind}: {e}"}


def get_wifi_state(req_id: str = "") -> dict[str, Any]:
    with tracker.measure("system_api.get_wifi", req_id=req_id):
        return _winrt_get_radio("WiFi")


def set_wifi(enabled: bool, req_id: str = "") -> dict[str, Any]:
    with tracker.measure("system_api.set_wifi", req_id=req_id, extra={"enabled": enabled}):
        return _winrt_set_radio("WiFi", enabled)


def connect_wifi(ssid: str, req_id: str = "") -> dict[str, Any]:
    clean = (ssid or "").strip()
    if not clean or len(clean) > 32 or re.search(r'[|;&><`^%"\n\r\x00]', clean) or clean.startswith("-"):
        return {"ok": False, "error": "Invalid Wi-Fi network name."}
    with tracker.measure("system_api.connect_wifi", req_id=req_id):
        try:
            out = subprocess.check_output(
                ["netsh", "wlan", "connect", f"name={clean}"],
                text=True, encoding="utf-8", errors="ignore", timeout=10,
                creationflags=_CREATE_NO_WINDOW,
            ).strip()
            ok = "successfully" in out.lower()
            return {"ok": ok, "ssid": clean, "message": out, "error": "" if ok else out}
        except Exception as e:
            return {"ok": False, "error": f"Could not connect to '{clean}': {e}"}


def get_bluetooth_state(req_id: str = "") -> dict[str, Any]:
    with tracker.measure("system_api.get_bluetooth", req_id=req_id):
        return _winrt_get_radio("Bluetooth")


def set_bluetooth(enabled: bool, req_id: str = "") -> dict[str, Any]:
    with tracker.measure("system_api.set_bluetooth", req_id=req_id, extra={"enabled": enabled}):
        return _winrt_set_radio("Bluetooth", enabled)


# =====================================================================
# Do Not Disturb / Focus Assist (Toast Registry + WNF Query/Update)
# =====================================================================
def _query_wnf_quiet_hours() -> int | None:
    try:
        ntdll = ctypes.WinDLL("ntdll")
        stamp = ctypes.c_uint32(0)
        buf = ctypes.create_string_buffer(64)
        size = ctypes.c_uint32(64)
        status = ntdll.NtQueryWnfStateData(
            ctypes.byref(_WNF_QUIET_HOURS), None, None, ctypes.byref(stamp), buf, ctypes.byref(size)
        )
        if status == 0 and size.value >= 1:
            return int(buf.raw[0])  # 0 = Off, 1 = Priority/DND On, 2 = Alarms only
    except Exception:
        pass
    return None


def _update_wnf_quiet_hours(mode: int) -> bool:
    """Update Windows Quiet Hours / DND WNF profile (0=Off, 1=On). Falls back gracefully."""
    try:
        ntdll = ctypes.WinDLL("ntdll")
        data = (ctypes.c_uint32 * 1)(int(mode))
        status = ntdll.NtUpdateWnfStateData(
            ctypes.byref(_WNF_QUIET_HOURS), ctypes.byref(data), ctypes.sizeof(data), None, None, 0, 0
        )
        return status == 0
    except Exception:
        return False


def _get_toast_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _TOAST_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, _TOAST_VALUE)
            return bool(int(val))
    except FileNotFoundError:
        return True
    except Exception:
        return True


def _set_toast_enabled(enabled: bool) -> bool:
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _TOAST_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, _TOAST_VALUE, 0, winreg.REG_DWORD, 1 if enabled else 0)
        return _get_toast_enabled() == enabled
    except Exception:
        return False


def get_dnd_state(req_id: str = "") -> dict[str, Any]:
    if not sys.platform.startswith("win"):
        return {"ok": False, "error": "Do Not Disturb control is only supported on Windows."}
    with tracker.measure("system_api.get_dnd", req_id=req_id):
        toasts_on = _get_toast_enabled()
        qh = _query_wnf_quiet_hours()
        # DND is considered ON if either Quiet Hours profile > 0 or global toasts disabled
        on = (qh is not None and qh > 0) or (not toasts_on)
        return {
            "ok": True,
            "on": on,
            "state": "On" if on else "Off",
            "quiet_hours_mode": qh,
            "toasts_enabled": toasts_on,
        }


def set_dnd(enabled: bool, req_id: str = "") -> dict[str, Any]:
    if not sys.platform.startswith("win"):
        return {"ok": False, "error": "Do Not Disturb control is only supported on Windows."}
    with tracker.measure("system_api.set_dnd", req_id=req_id, extra={"enabled": enabled}):
        before = get_dnd_state(req_id=req_id)
        wnf_ok = _update_wnf_quiet_hours(1 if enabled else 0)
        toast_ok = _set_toast_enabled(not enabled)
        after = get_dnd_state(req_id=req_id)
        ok = (after.get("on") == enabled) and (wnf_ok or toast_ok)
        return {
            "ok": ok,
            "before": before.get("state"),
            "target": "On" if enabled else "Off",
            "state": after.get("state"),
            "on": after.get("on"),
            "wnf_updated": wnf_ok,
            "toasts_updated": toast_ok,
            "error": "" if ok else "Could not verify Do Not Disturb state change on this Windows build.",
        }
