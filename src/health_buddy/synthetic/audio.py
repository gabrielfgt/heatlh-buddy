"""Voz sintética com perturbação controlada (jitter/shimmer/HNR/pausas).

Síntese por ciclo glotal: cada ciclo tem período perturbado (jitter) e amplitude
perturbada (shimmer); ruído aditivo controla o HNR. Permite validar o extrator de
biomarcadores e demonstrar a separação voz normal × alterada (fadiga/disartria).
"""

from __future__ import annotations

import numpy as np

_PRESETS = {
    "normal": dict(f0=135, jitter=0.005, shimmer=0.02, hnr_db=22, pause_ratio=0.10),
    # fadiga/disartria: mais perturbação, menos harmonicidade, mais pausas
    "alterada": dict(f0=128, jitter=0.025, shimmer=0.09, hnr_db=9, pause_ratio=0.32),
}


def generate_voice(
    sr: int = 16000,
    duration: float = 4.0,
    f0: float = 135.0,
    jitter: float = 0.005,
    shimmer: float = 0.02,
    hnr_db: float = 22.0,
    pause_ratio: float = 0.0,
    n_harmonics: int = 10,
    seed: int = 0,
) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(sr * duration)
    sig = np.zeros(n)

    cur = 0.0
    while cur < n:
        t0 = max(4.0, sr / f0 * (1.0 + jitter * rng.standard_normal()))
        amp = max(0.05, 1.0 + shimmer * rng.standard_normal())
        start = int(cur)
        length = int(t0)
        end = min(n, start + length)
        k = np.arange(end - start)
        if len(k) > 1:
            phase = 2 * np.pi * k / t0
            pulse = sum((1.0 / h) * np.sin(h * phase) for h in range(1, n_harmonics + 1))
            sig[start:end] += amp * pulse
        cur += t0

    sig_rms = np.sqrt(np.mean(sig**2)) + 1e-12
    noise_std = sig_rms / (10 ** (hnr_db / 20.0))
    sig = sig + rng.standard_normal(n) * noise_std

    if pause_ratio > 0:
        block = int(0.3 * sr)
        nb = max(1, n // block)
        n_sil = int(nb * pause_ratio)
        if n_sil > 0:
            for b in rng.choice(nb, size=min(n_sil, nb), replace=False):
                sig[b * block : (b + 1) * block] = 0.0

    m = np.max(np.abs(sig))
    return sig / m if m > 0 else sig


def generate_case(preset: str = "normal", **kwargs) -> np.ndarray:
    params = dict(_PRESETS[preset])
    params.update(kwargs)
    return generate_voice(**params)
