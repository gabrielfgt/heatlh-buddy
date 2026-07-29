"""Cinemática a partir de landmarks de pose.

Trabalha sobre um array de landmarks no layout do MediaPipe Pose (33 pontos).
Formato esperado: ndarray (T, 33, C) com C in {2, 3, 4}; se C >= 4, a coluna 3 é
a visibilidade (landmarks com visibility < min_visibility são descartados).

Calcula ângulos articulares (2D, plano da imagem), velocidade angular e índice de
simetria esquerda/direita, com suavização Savitzky-Golay.
"""

from __future__ import annotations

import numpy as np
from scipy.signal import savgol_filter

# Índices de landmark do MediaPipe Pose
LANDMARK = {
    "nose": 0,
    "left_shoulder": 11,
    "right_shoulder": 12,
    "left_elbow": 13,
    "right_elbow": 14,
    "left_wrist": 15,
    "right_wrist": 16,
    "left_hip": 23,
    "right_hip": 24,
    "left_knee": 25,
    "right_knee": 26,
    "left_ankle": 27,
    "right_ankle": 28,
}

# Cada junta: (proximal, vértice, distal) — o ângulo é medido no vértice.
JOINTS = {
    "left_knee": (23, 25, 27),
    "right_knee": (24, 26, 28),
    "left_elbow": (11, 13, 15),
    "right_elbow": (12, 14, 16),
    "left_shoulder": (23, 11, 13),   # quadril-ombro-cotovelo (abdução do braço)
    "right_shoulder": (24, 12, 14),
    "left_hip": (11, 23, 25),        # ombro-quadril-joelho
    "right_hip": (12, 24, 26),
}


def angle_at(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
    """Ângulo interno (graus) no vértice `b`, formado por a-b-c. NaN se degenerado."""
    v1 = a - b
    v2 = c - b
    n1 = np.linalg.norm(v1)
    n2 = np.linalg.norm(v2)
    if n1 < 1e-9 or n2 < 1e-9:
        return float("nan")
    cosang = float(np.dot(v1, v2) / (n1 * n2))
    cosang = max(-1.0, min(1.0, cosang))
    return float(np.degrees(np.arccos(cosang)))


def _interp_nan(series: np.ndarray) -> np.ndarray:
    """Interpola linearmente NaNs (ex.: frames com baixa visibilidade)."""
    s = series.copy()
    idx = np.arange(len(s))
    good = ~np.isnan(s)
    if good.sum() == 0:
        return s
    if good.sum() < len(s):
        s[~good] = np.interp(idx[~good], idx[good], s[good])
    return s


def joint_angle_series(
    landmarks: np.ndarray,
    joint: str,
    min_visibility: float = 0.5,
    smooth: bool = True,
) -> np.ndarray:
    """Série temporal (T,) do ângulo de uma junta, suavizada."""
    if joint not in JOINTS:
        raise KeyError(f"junta desconhecida: {joint}")
    ai, bi, ci = JOINTS[joint]
    lm = np.asarray(landmarks, dtype=float)
    T = lm.shape[0]
    has_vis = lm.shape[-1] >= 4
    out = np.full(T, np.nan)
    for t in range(T):
        if has_vis:
            vis = lm[t, [ai, bi, ci], 3]
            if np.any(vis < min_visibility):
                continue
        a, b, c = lm[t, ai, :2], lm[t, bi, :2], lm[t, ci, :2]
        out[t] = angle_at(a, b, c)

    out = _interp_nan(out)
    if smooth and T >= 7:
        win = min(11, T if T % 2 == 1 else T - 1)
        if win >= 5:
            out = savgol_filter(out, window_length=win, polyorder=2)
    return out


def angular_velocity(series: np.ndarray, fps: float) -> np.ndarray:
    """Velocidade angular (graus/s)."""
    return np.gradient(series) * fps


def symmetry_index(left: np.ndarray, right: np.ndarray) -> float:
    """Diferença média absoluta (graus) entre os lados. 0 = simétrico."""
    n = min(len(left), len(right))
    if n == 0:
        return float("nan")
    return float(np.nanmean(np.abs(left[:n] - right[:n])))
