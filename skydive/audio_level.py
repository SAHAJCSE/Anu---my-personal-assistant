"""Real-time microphone audio energy analyzer (RMS + Peak + Dynamic Noise Gate + FFT bands).

Zero extra dependencies (uses numpy already installed in .venv).
Designed for ultra-low latency (~30 ms frames) with zero UI-thread blocking.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class AudioLevelFrame:
    rms: float
    peak: float
    energy: float
    bands: tuple[float, ...]
    speech_active: bool
    noise_floor: float
    ts: float


class AudioLevelTracker:
    """Tracks live voice energy with adaptive noise floor, hysteresis gate, and speech-band FFT."""

    def __init__(self, bars: int = 28, sample_rate: int = 16000):
        self.bars = max(4, int(bars))
        self.sample_rate = max(8000, int(sample_rate))
        self._half = (self.bars + 1) // 2
        self._noise_floor = 0.004
        self._warmup = 0
        self._gate_open = False
        self._window_cache: dict[int, object] = {}

    def reset(self) -> None:
        self._noise_floor = 0.004
        self._warmup = 0
        self._gate_open = False

    def _hann(self, n: int):
        import numpy as np
        w = self._window_cache.get(n)
        if w is None:
            w = np.hanning(n).astype("float32")
            self._window_cache[n] = w
        return w

    def _compress(self, raw_above: float, floor: float) -> float:
        """Perceptual compression: quiet speech visibly moves bars; loud speech reaches 1.0 cleanly."""
        if raw_above <= 0.0:
            return 0.0
        # Normalize relative to headroom so soft speech (~0.008) -> ~0.28 and loud (~0.10+) -> ~0.95
        ref = max(0.055, floor * 10.0)
        norm = min(1.0, raw_above / ref)
        return math.pow(norm, 0.58)

    def analyze(self, samples, sample_rate: int | None = None) -> AudioLevelFrame:
        """Analyze one mono float32 audio frame (~32 ms) and return an AudioLevelFrame."""
        import numpy as np

        sr = int(sample_rate or self.sample_rate)
        arr = np.asarray(samples, dtype="float32").ravel()
        now = time.monotonic()
        if arr.size == 0:
            return AudioLevelFrame(0.0, 0.0, 0.0, (0.0,) * self.bars, False, self._noise_floor, now)

        # Remove DC offset so mic bias never lifts bars during silence
        arr = arr - float(np.mean(arr))
        rms = float(np.sqrt(np.mean(arr * arr)))
        peak = float(np.max(np.abs(arr)))
        # Blend RMS (sustained energy) with peak (crisp consonant/syllable transients)
        combined = (0.72 * rms) + (0.28 * peak)

        # Adaptive ambient noise floor tracker:
        # - Initializes quickly over first 6 frames (~190 ms)
        # - Follows downward fast so quiet rooms settle cleanly
        # - Creeps upward very slowly only when gate is closed so speech never raises the gate!
        if self._warmup < 6:
            self._warmup += 1
            if self._warmup == 1:
                self._noise_floor = max(0.0015, min(0.025, rms))
            else:
                self._noise_floor = 0.7 * self._noise_floor + 0.3 * max(0.0015, min(0.025, rms))
        elif not self._gate_open:
            if rms < self._noise_floor:
                self._noise_floor = 0.78 * self._noise_floor + 0.22 * max(0.0015, rms)
            else:
                self._noise_floor = 0.985 * self._noise_floor + 0.015 * min(0.025, rms)
        self._noise_floor = max(0.0015, min(0.025, self._noise_floor))

        # Hysteresis noise gate: catches quiet speech without chattering on room hum
        open_thr = max(0.0042, self._noise_floor * 2.15)
        close_thr = max(0.0030, self._noise_floor * 1.45)
        if not self._gate_open and combined >= open_thr:
            self._gate_open = True
        elif self._gate_open and combined < close_thr:
            self._gate_open = False

        if not self._gate_open:
            return AudioLevelFrame(rms, peak, 0.0, (0.0,) * self.bars, False, self._noise_floor, now)

        above = max(0.0, combined - close_thr * 0.85)
        energy = self._compress(above, self._noise_floor)

        # Real FFT speech-band energy (120 Hz - 4200 Hz) mapped symmetrically from center outward
        if arr.size >= 64:
            spec = np.abs(np.fft.rfft(arr * self._hann(arr.size)))
            freqs = np.fft.rfftfreq(arr.size, d=1.0 / sr)
            # Log-spaced speech bands for natural voice contour
            edges = np.geomspace(120.0, min(4200.0, sr * 0.45), self._half + 1)
            half_vals: list[float] = []
            max_mag = float(np.max(spec)) + 1e-6
            for i in range(self._half):
                mask = (freqs >= edges[i]) & (freqs < edges[i + 1])
                if np.any(mask):
                    mag = float(np.mean(spec[mask]))
                else:
                    idx = int(np.argmin(np.abs(freqs - edges[i])))
                    mag = float(spec[idx])
                # Blend normalized spectrum shape with true calibrated voice energy!
                rel = math.pow(min(1.0, mag / max_mag), 0.55)
                center_weight = 1.0 - (i / max(1, self._half)) * 0.35
                half_vals.append(max(0.0, min(1.0, energy * (0.48 + 0.58 * rel) * center_weight)))
        else:
            half_vals = [
                max(0.0, min(1.0, energy * (1.0 - (i / max(1, self._half)) * 0.45)))
                for i in range(self._half)
            ]

        # Mirror center-outward for crisp symmetrical pill aesthetic
        left = list(reversed(half_vals))
        right = half_vals[1:] if (self.bars % 2 == 1) else half_vals
        full = (left + right)[: self.bars]
        return AudioLevelFrame(rms, peak, energy, tuple(full), True, self._noise_floor, now)
