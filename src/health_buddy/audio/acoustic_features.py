"""Biomarcadores acústicos em NumPy/SciPy.

Implementa os algoritmos canônicos de forma determinística:
- F0 (autocorrelação por frame);
- jitter local (perturbação de período), shimmer local (perturbação de amplitude);
- HNR (harmonicidade → dB);
- CPPS (cepstral peak prominence);
- features temporais robustas: pausas, fração vocalizada (proxy de taxa de fala).

Em produção, praat-parselmouth/openSMILE dão implementações de referência; aqui a
versão em NumPy mantém o MVP sem dependências pesadas e é validável contra sinais
sintéticos com perturbação conhecida.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

_F0_MIN = 75.0
_F0_MAX = 400.0


@dataclass
class AcousticFeatures:
    f0_mean: float
    f0_std: float
    jitter_local: float       # fração (×100 = %)
    shimmer_local: float      # fração (×100 = %)
    hnr_db: float
    cpps: float               # dB
    rms_mean: float
    voiced_fraction: float    # proxy de taxa de fala
    pause_ratio: float
    n_pauses: int
    voiced_frames: int
    reliable: bool

    def as_dict(self) -> dict:
        d = asdict(self)
        return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in d.items()}


def _frame(sig: np.ndarray, win: int, hop: int) -> np.ndarray:
    if len(sig) < win:
        return np.empty((0, win))
    n = 1 + (len(sig) - win) // hop
    idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
    return sig[idx]


def _f0_autocorr(frame: np.ndarray, sr: int) -> tuple[float, float]:
    """Retorna (f0, harmonicidade) para um frame. f0=0 se não vocalizado."""
    x = frame - np.mean(frame)
    if np.sum(x**2) < 1e-9:
        return 0.0, 0.0
    r = np.correlate(x, x, mode="full")[len(x) - 1 :]
    r0 = r[0]
    if r0 <= 0:
        return 0.0, 0.0
    min_lag = int(sr / _F0_MAX)
    max_lag = min(int(sr / _F0_MIN), len(r) - 1)
    if max_lag <= min_lag:
        return 0.0, 0.0
    seg = r[min_lag : max_lag + 1]
    peak = int(np.argmax(seg)) + min_lag
    harmonicity = float(r[peak] / r0)
    if harmonicity < 0.3:
        return 0.0, harmonicity
    return sr / peak, harmonicity


def _cpp(frame: np.ndarray, sr: int) -> float:
    """Cepstral Peak Prominence (dB) de um frame."""
    x = frame - np.mean(frame)
    if np.sum(x**2) < 1e-9:
        return 0.0
    spectrum = np.fft.rfft(x * np.hanning(len(x)))
    log_mag = np.log(np.abs(spectrum) + 1e-12)
    cepstrum = np.fft.irfft(log_mag)
    min_q = int(sr / _F0_MAX)
    max_q = min(int(sr / _F0_MIN), len(cepstrum) - 1)
    if max_q <= min_q + 2:
        return 0.0
    q = np.arange(min_q, max_q + 1)
    c = cepstrum[min_q : max_q + 1]
    peak_i = int(np.argmax(c))
    # baseline por regressão linear na faixa de quefrência
    coef = np.polyfit(q, c, 1)
    baseline = np.polyval(coef, q)
    prominence = float(c[peak_i] - baseline[peak_i])
    return max(0.0, prominence * 10.0)  # escala p/ dB-like


def extract_features(
    waveform: np.ndarray, sr: int, frame_ms: float = 40.0, hop_ms: float = 10.0
) -> AcousticFeatures:
    sig = np.asarray(waveform, dtype=float)
    if sig.size == 0:
        return AcousticFeatures(0, 0, 0, 0, 0, 0, 0, 0, 1.0, 0, 0, False)
    peak = np.max(np.abs(sig))
    if peak > 0:
        sig = sig / peak

    win = int(frame_ms / 1000 * sr)
    hop = int(hop_ms / 1000 * sr)
    frames = _frame(sig, win, hop)
    if frames.shape[0] == 0:
        return AcousticFeatures(0, 0, 0, 0, 0, 0, 0, 0, 1.0, 0, 0, False)

    rms = np.sqrt(np.mean(frames**2, axis=1))
    voiced_thr = max(np.max(rms) * 0.15, 1e-4)
    voiced_mask = rms > voiced_thr

    f0s, harms, amps, cpps_vals = [], [], [], []
    for i, fr in enumerate(frames):
        if not voiced_mask[i]:
            continue
        f0, h = _f0_autocorr(fr, sr)
        if f0 > 0:
            f0s.append(f0)
            harms.append(min(max(h, 1e-3), 0.999))
            amps.append(rms[i])
            cpps_vals.append(_cpp(fr, sr))

    voiced_frames = len(f0s)
    reliable = voiced_frames >= 20

    if voiced_frames >= 2:
        f0_arr = np.array(f0s)
        periods = 1.0 / f0_arr
        jitter = float(np.mean(np.abs(np.diff(periods))) / np.mean(periods))
        amp_arr = np.array(amps)
        shimmer = float(np.mean(np.abs(np.diff(amp_arr))) / (np.mean(amp_arr) + 1e-12))
        harm_arr = np.array(harms)
        hnr = float(np.mean(10 * np.log10(harm_arr / (1 - harm_arr))))
        f0_mean, f0_std = float(np.mean(f0_arr)), float(np.std(f0_arr))
        cpps = float(np.mean(cpps_vals)) if cpps_vals else 0.0
    else:
        jitter = shimmer = hnr = f0_mean = f0_std = cpps = 0.0

    # Pausas: sequências de frames não-vocalizados
    total = len(voiced_mask)
    silent = ~voiced_mask
    pause_ratio = float(np.mean(silent))
    n_pauses = 0
    min_pause_frames = int(0.2 * 1000 / hop_ms)  # >= 200 ms
    run = 0
    for s in silent:
        if s:
            run += 1
        else:
            if run >= min_pause_frames:
                n_pauses += 1
            run = 0
    if run >= min_pause_frames:
        n_pauses += 1

    return AcousticFeatures(
        f0_mean=f0_mean,
        f0_std=f0_std,
        jitter_local=jitter,
        shimmer_local=shimmer,
        hnr_db=hnr,
        cpps=cpps,
        rms_mean=float(np.mean(rms)),
        voiced_fraction=float(np.mean(voiced_mask)),
        pause_ratio=pause_ratio,
        n_pauses=n_pauses,
        voiced_frames=voiced_frames,
        reliable=reliable,
    )
