"""Movimentação do paciente como SÉRIE TEMPORAL derivada.

O requisito de "padrões de movimentação do paciente" é atendido aqui reusando o
mesmo motor estatístico dos vitais (baseline robusto por paciente), sobre duas
fontes **medidas** — nunca sintéticas:

1. **coluna `activity` do CSV de vitais** — contagem de eventos de movimento por
   janela, como um sensor de leito ou actigrafia entrega (`unit="eventos/janela"`);
2. **deslocamento dos landmarks reais do vídeo** — `activity_from_landmarks`
   transforma a pose extraída em fração de quadro por segundo
   (`unit="fração de quadro/s"`).

Cuidado de unidade, que é o que fazia este módulo ser perigoso e não só inerte: o
limiar de imobilidade **depende da fonte**. O default histórico (1.0) faz sentido
para contagem de eventos e marcaria *todo* vídeo como imóvel, porque o índice de
landmarks vive na casa dos centésimos. Por isso a unidade é explícita no
construtor e cada chamador passa o limiar da sua escala.

Honestidade: os limiares são heurísticos e **não têm calibração clínica**. O que o
módulo entrega é um sinal exploratório, declarado como tal na proveniência.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np

from health_buddy.schemas import HealthEvent, Modality, Severity
from health_buddy.vitals.robust_stats import RobustBaseline

#: Imobilidade no índice de landmarks: menos de 1% da altura do quadro por segundo.
LANDMARK_STILL_THRESHOLD = 0.01

_CONTEXT_TEXT = {
    "internação": "Imobilidade prolongada — verificar risco de queda/deterioração",
    "sessão": "Sem movimento durante a sessão — possível interrupção do exercício ou fadiga",
}


class MovementMonitor:
    def __init__(
        self,
        patient_id: str,
        immobility_threshold: float = 1.0,
        immobility_windows: int = 5,
        *,
        unit: str = "eventos/janela",
        context: str = "internação",
    ) -> None:
        self.patient_id = patient_id
        self.immobility_threshold = immobility_threshold
        self.immobility_windows = immobility_windows
        self.unit = unit
        self.context = context
        self._baseline = RobustBaseline(window=30, z_threshold=3.0, min_samples=8)
        self._consecutive_still = 0

    def update(self, timestamp: datetime, activity_level: float) -> list[HealthEvent]:
        """`activity_level` na unidade declarada em `unit`."""
        events: list[HealthEvent] = []
        reading = self._baseline.update("activity", activity_level)

        if activity_level <= self.immobility_threshold:
            self._consecutive_still += 1
        else:
            self._consecutive_still = 0

        if self._consecutive_still == self.immobility_windows:
            events.append(
                HealthEvent(
                    patient_id=self.patient_id,
                    modality=Modality.VITAL,
                    timestamp=timestamp,
                    event_type="imobilidade_prolongada",
                    severity=Severity.MEDIUM,
                    source="movement",
                    metrics={
                        "activity_level": activity_level,
                        "windows": self._consecutive_still,
                        "threshold": self.immobility_threshold,
                        "unit": self.unit,
                    },
                    explanation=_CONTEXT_TEXT.get(self.context, _CONTEXT_TEXT["internação"]),
                )
            )

        if reading.is_anomaly and reading.robust_z > 0:
            events.append(
                HealthEvent(
                    patient_id=self.patient_id,
                    modality=Modality.VITAL,
                    timestamp=timestamp,
                    event_type="agitacao_anomala",
                    severity=Severity.LOW,
                    confidence=min(1.0, abs(reading.robust_z) / 6.0),
                    source="movement",
                    metrics={
                        "activity_level": activity_level,
                        "robust_z": round(reading.robust_z, 2),
                        "unit": self.unit,
                    },
                    explanation="Agitação acima do baseline individual do paciente",
                )
            )
        return events


def activity_from_landmarks(
    landmarks: np.ndarray,
    *,
    fps: float = 10.0,
    window_s: float = 2.0,
    min_visibility: float = 0.5,
) -> np.ndarray:
    """Índice de atividade por janela, medido dos landmarks REAIS do vídeo.

    Deslocamento médio em `(x, y)` dos landmarks visíveis entre quadros
    consecutivos, convertido para **fração de quadro por segundo** e agregado em
    janelas de `window_s`. Landmarks de baixa visibilidade entram com peso zero:
    um ponto que o MediaPipe não viu não é um ponto que ficou parado.

    `landmarks` é `(T, 33, 4)` = `[x, y, z, visibility]`, o formato de
    `video/pose_extractor.extract_landmarks`.
    """
    arr = np.asarray(landmarks, dtype=float)
    if arr.ndim != 3 or arr.shape[0] < 2:
        return np.asarray([], dtype=float)

    xy = arr[:, :, :2]
    vis = arr[:, :, 3] >= min_visibility if arr.shape[2] > 3 else np.ones(arr.shape[:2], bool)
    # Só conta o par de quadros em que o landmark foi visto nos dois.
    both = vis[1:] & vis[:-1]
    step = np.linalg.norm(xy[1:] - xy[:-1], axis=2)

    counts = both.sum(axis=1)
    per_frame = np.where(counts > 0, np.where(both, step, 0.0).sum(axis=1) / np.maximum(counts, 1), 0.0)
    per_frame *= fps  # deslocamento por segundo, não por quadro

    per_window = max(1, round(window_s * fps))
    usable = (len(per_frame) // per_window) * per_window
    if usable == 0:
        return np.asarray([float(per_frame.mean())])
    return per_frame[:usable].reshape(-1, per_window).mean(axis=1)


def monitor_activity_series(
    series,
    patient_id: str,
    *,
    base_timestamp: datetime,
    step: timedelta,
    threshold: float,
    unit: str,
    context: str,
    immobility_windows: int = 5,
) -> list[HealthEvent]:
    """Roda o monitor sobre uma série já medida e devolve os eventos."""
    monitor = MovementMonitor(
        patient_id,
        immobility_threshold=threshold,
        immobility_windows=immobility_windows,
        unit=unit,
        context=context,
    )
    events: list[HealthEvent] = []
    for i, level in enumerate(series):
        if level is None:
            continue
        events.extend(monitor.update(base_timestamp + step * i, float(level)))
    return events
