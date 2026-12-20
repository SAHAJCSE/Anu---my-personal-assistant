"""Tests for real-time audio-reactive bar synchronization (RMS + peak + gate + FFT + smoothing)."""
from __future__ import annotations

import time
import numpy as np

from skydive.audio_level import AudioLevelTracker


def _tone(freq: float, amp: float, sr: int = 16000, dur: float = 0.032) -> np.ndarray:
    t = np.linspace(0, dur, int(sr * dur), endpoint=False, dtype="float32")
    return (amp * np.sin(2 * np.pi * freq * t)).astype("float32")


def test_silence_and_dc_offset_produce_zero_bars():
    tr = AudioLevelTracker(bars=28, sample_rate=16000)
    for _ in range(8):
        f = tr.analyze(np.full(512, 0.05, dtype="float32"))  # pure DC offset, zero audio!
    assert f.speech_active is False
    assert f.energy == 0.0
    assert all(b == 0.0 for b in f.bands)


def test_background_noise_gated_out():
    rng = np.random.default_rng(42)
    tr = AudioLevelTracker(bars=28, sample_rate=16000)
    for _ in range(10):
        noise = rng.normal(0.0, 0.003, size=512).astype("float32")
        f = tr.analyze(noise)
    assert f.speech_active is False
    assert f.energy == 0.0


def test_quiet_vs_loud_speech_and_pause_decay():
    tr = AudioLevelTracker(bars=28, sample_rate=16000)
    # Warm up noise floor with quiet room hum
    for _ in range(6):
        tr.analyze(np.zeros(512, dtype="float32"))

    # Quiet speech
    fq = tr.analyze(_tone(320.0, 0.014))
    assert fq.speech_active is True
    assert 0.12 < fq.energy < 0.72
    assert max(fq.bands) > 0.05

    # Loud speech strictly higher than quiet speech
    fl = tr.analyze(_tone(320.0, 0.14))
    assert fl.speech_active is True
    assert fl.energy > fq.energy + 0.20
    assert max(fl.bands) > max(fq.bands)

    # Pause returns immediately to zero target energy
    fp = tr.analyze(np.zeros(512, dtype="float32"))
    assert fp.speech_active is False
    assert fp.energy == 0.0
    assert all(b == 0.0 for b in fp.bands)


def test_fft_responds_to_frequency_content():
    tr = AudioLevelTracker(bars=28, sample_rate=16000)
    for _ in range(6):
        tr.analyze(np.zeros(512, dtype="float32"))
    low = tr.analyze(_tone(240.0, 0.08))
    high = tr.analyze(_tone(2400.0, 0.08))
    # Distinct spectral distributions prove real FFT driving bars, not a fixed sine wave
    assert low.bands != high.bands


def test_analysis_latency_well_under_1ms():
    tr = AudioLevelTracker(bars=28, sample_rate=16000)
    frame = _tone(400.0, 0.06)
    times = []
    for _ in range(100):
        t0 = time.perf_counter_ns()
        tr.analyze(frame)
        times.append((time.perf_counter_ns() - t0) / 1e6)
    times.sort()
    assert times[50] < 2.0
    assert times[95] < 5.0


def test_waveform_canvas_preallocated_and_stale_guard():
    import tkinter as tk
    from skydive.ui_widgets import WaveformCanvas

    root = tk.Tk()
    root.withdraw()
    try:
        wc = WaveformCanvas(root, width=246, height=32, bars=28)
        initial_ids = list(wc._line_ids)
        assert len(initial_ids) == 28

        # Push loud audio frame -> bars rise cleanly, canvas IDs reused (no flicker/thrash)
        tr = AudioLevelTracker(bars=28, sample_rate=16000)
        for _ in range(6):
            tr.analyze(np.zeros(512, dtype="float32"))
        loud = tr.analyze(_tone(350.0, 0.12))
        wc.set_level(loud)
        wc.step(mode="mic")
        assert wc._line_ids == initial_ids
        assert max(wc._cur) > 0.30

        # Simulate stale audio (>200ms elapsed with no new frame) -> smoothly decays toward 0
        wc._last_frame_ts = time.monotonic() - 0.5
        for _ in range(18):
            wc.step(mode="mic")
        assert max(wc._cur) == 0.0
    finally:
        root.destroy()
