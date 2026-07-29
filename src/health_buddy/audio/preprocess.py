"""Pré-processamento de áudio: carregar, normalizar, resample, VAD simples.

Sem librosa/soundfile (extra [audio]) o carregamento de WAV usa o módulo stdlib
`wave` para PCM 16-bit — suficiente para a demo. Fluxos sintéticos passam o array
diretamente, sem tocar em disco.
"""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

TARGET_SR = 16000


def load_wav(path: str | Path) -> tuple[np.ndarray, int]:
    """Carrega WAV mono/estéreo (PCM 16-bit) como float32 em [-1, 1]."""
    try:  # caminho preferencial: soundfile (suporta mais formatos)
        import soundfile as sf

        data, sr = sf.read(str(path), dtype="float32")
        if data.ndim > 1:
            data = data.mean(axis=1)
        return data.astype(float), int(sr)
    except ImportError:
        pass
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        n = wf.getnframes()
        raw = wf.readframes(n)
        data = np.frombuffer(raw, dtype=np.int16).astype(float) / 32768.0
        if wf.getnchannels() > 1:
            data = data.reshape(-1, wf.getnchannels()).mean(axis=1)
    return data, sr


def resample(sig: np.ndarray, sr: int, target_sr: int = TARGET_SR) -> tuple[np.ndarray, int]:
    if sr == target_sr:
        return sig, sr
    n_out = int(round(len(sig) * target_sr / sr))
    x_old = np.linspace(0, 1, len(sig))
    x_new = np.linspace(0, 1, n_out)
    return np.interp(x_new, x_old, sig), target_sr


def energy_vad(sig: np.ndarray, sr: int, frame_ms: float = 30.0, thr_ratio: float = 0.15) -> np.ndarray:
    """Máscara booleana de voz por frame (VAD por energia)."""
    win = int(frame_ms / 1000 * sr)
    if win <= 0 or len(sig) < win:
        return np.array([len(sig) > 0])
    n = len(sig) // win
    frames = sig[: n * win].reshape(n, win)
    rms = np.sqrt(np.mean(frames**2, axis=1))
    return rms > max(np.max(rms) * thr_ratio, 1e-5)
