"""Gerador de landmarks de pose sintéticos (layout MediaPipe, 33 pontos).

Produz coordenadas COERENTES via cinemática direta: define ângulos-alvo por
repetição e posiciona os landmarks de forma que a cinemática recupere exatamente
esses ângulos. Permite injetar anomalias controladas — ROM reduzido, assimetria
esquerda/direita e tremor — para exercitar as regras de desvio.
"""

from __future__ import annotations

import numpy as np

# Esqueleto em pé, normalizado (y para baixo, como no MediaPipe). (33, 2)
_BASE = {
    0: (0.50, 0.10),   # nose
    11: (0.42, 0.30),  # left_shoulder
    12: (0.58, 0.30),  # right_shoulder
    13: (0.40, 0.45),  # left_elbow
    14: (0.60, 0.45),  # right_elbow
    15: (0.39, 0.60),  # left_wrist
    16: (0.61, 0.60),  # right_wrist
    23: (0.45, 0.55),  # left_hip
    24: (0.55, 0.55),  # right_hip
    25: (0.45, 0.75),  # left_knee
    26: (0.55, 0.75),  # right_knee
    27: (0.45, 0.95),  # left_ankle
    28: (0.55, 0.95),  # right_ankle
}


def _base_frame() -> np.ndarray:
    frame = np.zeros((33, 2), dtype=float)
    for idx, (x, y) in _BASE.items():
        frame[idx] = (x, y)
    return frame


def _set_distal(
    frame: np.ndarray, prox: int, vertex: int, distal: int, theta_deg: float, length: float
) -> None:
    """Posiciona `distal` para que o ângulo interno em `vertex` (prox-vertex-distal) = theta."""
    u1 = frame[prox] - frame[vertex]
    gamma = np.arctan2(u1[1], u1[0])
    ang = gamma - np.radians(theta_deg)
    frame[distal] = frame[vertex] + length * np.array([np.cos(ang), np.sin(ang)])


def _oscillation(n: int, n_reps: int, top: float, bottom: float) -> np.ndarray:
    """Série que vai de `top` a `bottom` e volta, `n_reps` vezes (meia-cosseno por rep)."""
    t = np.linspace(0, n_reps * 2 * np.pi, n)
    # cos: começa em top (cos=1), desce a bottom (cos=-1)
    return top + (bottom - top) * (1 - np.cos(t)) / 2.0


def generate_exercise(
    exercise: str = "squat",
    n_reps: int = 6,
    fps: float = 15.0,
    duration_per_rep_s: float = 2.0,
    rom: float = 85.0,
    asymmetry: float = 0.0,
    tremor: float = 0.0,
    visibility: float = 1.0,
    seed: int = 0,
) -> np.ndarray:
    """Retorna landmarks (T, 33, 4) [x, y, z=0, visibility].

    - rom: amplitude do ângulo-alvo (graus). Reduzir simula ROM prejudicado.
    - asymmetry: 0..1, quanto o lado direito faz a MENOS que o esquerdo.
    - tremor: desvio-padrão de ruído adicionado às coordenadas (compensação/tremor).
    """
    rng = np.random.default_rng(seed)
    n = int(n_reps * duration_per_rep_s * fps)
    L1_L2 = 0.20  # comprimento de segmento (thigh/shank, upper/forearm)

    rom_r = rom * (1.0 - asymmetry)

    if exercise == "squat":
        # Joelho: 180° (em pé) → 180-rom (agachado). Vértice = joelho.
        theta_L = _oscillation(n, n_reps, top=178.0, bottom=178.0 - rom)
        theta_R = _oscillation(n, n_reps, top=178.0, bottom=178.0 - rom_r)
        chains = [("left", 23, 25, 27, theta_L), ("right", 24, 26, 28, theta_R)]
    elif exercise == "arm_raise":
        # Ombro: ~25° (braço baixo) → 25+rom (braço elevado). Vértice = ombro.
        theta_L = _oscillation(n, n_reps, top=25.0, bottom=25.0 + rom)
        theta_R = _oscillation(n, n_reps, top=25.0, bottom=25.0 + rom_r)
        chains = [("left", 23, 11, 13, theta_L), ("right", 24, 12, 14, theta_R)]
    else:
        raise ValueError(f"exercício desconhecido: {exercise}")

    out = np.zeros((n, 33, 4), dtype=float)
    for t in range(n):
        frame = _base_frame()
        for _side, prox, vertex, distal, theta in chains:
            _set_distal(frame, prox, vertex, distal, float(theta[t]), L1_L2)
            if exercise == "arm_raise":
                # estende o punho a partir do cotovelo (braço reto) p/ ROM do ombro
                wrist = distal + 2  # 13->15, 14->16
                u = frame[distal] - frame[vertex]
                nu = np.linalg.norm(u)
                if nu > 1e-9:
                    frame[wrist] = frame[distal] + (L1_L2 * 0.9) * (u / nu)
        if tremor > 0:
            frame = frame + rng.normal(0, tremor, frame.shape)
        out[t, :, :2] = frame
        out[t, :, 3] = visibility
    return out
