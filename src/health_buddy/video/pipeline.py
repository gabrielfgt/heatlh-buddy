"""Pipeline batch de análise de vídeo (worker por sessão).

Orquestra: landmarks → cinemática → repetições/ROM → regras → HealthEvent.
Aceita landmarks já extraídos (para rodar offline com pose sintética) ou um
caminho de vídeo (extração via MediaPipe, se instalado).
"""

from __future__ import annotations

from datetime import datetime

import numpy as np

from health_buddy.store.event_store import EventStore
from health_buddy.video.anomaly_rules import ExerciseConfig, VideoSessionResult, evaluate, load_exercise


def analyze_landmarks(
    landmarks: np.ndarray,
    exercise: str | ExerciseConfig = "squat",
    patient_id: str = "unknown",
    base_timestamp: datetime | None = None,
    store: EventStore | None = None,
) -> VideoSessionResult:
    cfg = exercise if isinstance(exercise, ExerciseConfig) else load_exercise(exercise)
    result = evaluate(landmarks, cfg, patient_id=patient_id, base_timestamp=base_timestamp)
    if store is not None:
        for e in result.events:
            store.append(e)
    return result


def analyze_video_file(
    video_path: str,
    exercise: str = "squat",
    patient_id: str = "unknown",
    base_timestamp: datetime | None = None,
    store: EventStore | None = None,
) -> VideoSessionResult:
    """Extrai pose do vídeo (MediaPipe) e analisa. Requer o extra [video]."""
    from health_buddy.video.pose_extractor import extract_landmarks

    landmarks = extract_landmarks(video_path, target_fps=load_exercise(exercise).fps)
    return analyze_landmarks(
        landmarks, exercise=exercise, patient_id=patient_id,
        base_timestamp=base_timestamp, store=store,
    )
