"""Contagem de repetições e ROM (amplitude de movimento) por repetição.

Detecta ciclos de flexão-extensão como vales na série do ângulo-alvo (via
scipy.signal.find_peaks) e mede a ROM em cada ciclo.

Robustez honesta: a CONTAGEM tolera variação de ângulo de câmera (a periodicidade
sobrevive ao foreshortening). A ROM absoluta, não — deve ser lida como tendência
relativa intra-paciente sob protocolo de captura fixo.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.signal import find_peaks


@dataclass
class RepResult:
    count: int
    rom_per_rep: list[float] = field(default_factory=list)
    rep_indices: list[int] = field(default_factory=list)
    rom_mean: float = float("nan")
    rom_min: float = float("nan")
    rom_max: float = float("nan")

    def as_metrics(self) -> dict[str, float | int | list]:
        return {
            "reps": self.count,
            "rom_mean": None if np.isnan(self.rom_mean) else round(self.rom_mean, 1),
            "rom_min": None if np.isnan(self.rom_min) else round(self.rom_min, 1),
            "rom_max": None if np.isnan(self.rom_max) else round(self.rom_max, 1),
            "rom_per_rep": [round(r, 1) for r in self.rom_per_rep],
        }


def count_reps(
    series: np.ndarray,
    fps: float = 15.0,
    min_prominence: float = 15.0,
    min_distance_s: float = 0.5,
) -> RepResult:
    """Conta repetições (vales de flexão) e calcula ROM por repetição."""
    series = np.asarray(series, dtype=float)
    if series.size < 3:
        return RepResult(count=0)

    distance = max(1, int(min_distance_s * fps))
    # Vales = flexão máxima → picos na série invertida.
    valleys, _ = find_peaks(-series, prominence=min_prominence, distance=distance)

    if len(valleys) == 0:
        return RepResult(count=0)

    # Fronteiras de cada repetição: pontos médios entre vales consecutivos.
    bounds = [0]
    for i in range(len(valleys) - 1):
        bounds.append((valleys[i] + valleys[i + 1]) // 2)
    bounds.append(len(series) - 1)

    roms: list[float] = []
    for i in range(len(valleys)):
        lo, hi = bounds[i], bounds[i + 1]
        seg = series[lo : hi + 1]
        if seg.size:
            roms.append(float(np.max(seg) - np.min(seg)))

    roms_arr = np.array(roms) if roms else np.array([np.nan])
    return RepResult(
        count=len(valleys),
        rom_per_rep=roms,
        rep_indices=[int(v) for v in valleys],
        rom_mean=float(np.nanmean(roms_arr)),
        rom_min=float(np.nanmin(roms_arr)),
        rom_max=float(np.nanmax(roms_arr)),
    )
