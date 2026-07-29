"""Extração de pose com MediaPipe Pose (adapter obrigatório para vídeo real).

Escolha sobre OpenPose: MediaPipe é Apache-2.0, entrega 33 landmarks 3D e roda em
CPU via pip. Requer o extra `[video]`.

Se o extra não estiver instalado, este módulo **falha explicitamente**. Vídeo
enviado por um clínico nunca é trocado por pose sintética — ver `errors.py`.

Performance: 5–10 fps já basta para cinesioterapia (um vídeo de 10 min a 30 fps
são 18k quadros); o subsampling é parte do projeto, não contingência.
"""

from __future__ import annotations

import numpy as np

from health_buddy.errors import MediaAnalysisError

_MAX_FRAMES = 3_000  # ~5 min a 10 fps: teto de memória por sessão


def pose_available() -> bool:
    """True se MediaPipe + OpenCV estão instalados neste ambiente."""
    import importlib.util

    return all(importlib.util.find_spec(m) is not None for m in ("mediapipe", "cv2"))


def extract_landmarks(
    video_path: str, target_fps: float = 10.0, max_frames: int = _MAX_FRAMES
) -> np.ndarray:  # pragma: no cover - requer o extra [video]
    """Landmarks `(T, 33, 4)` = `[x, y, z, visibility]` amostrados a `target_fps`.

    Levanta `MediaAnalysisError` se o extra não estiver instalado, se o vídeo não
    abrir, ou se nenhuma pessoa for detectada (analisar isso como se fosse pose
    válida produziria métricas cinemáticas sem significado).
    """
    try:
        import cv2
        import mediapipe as mp
    except ImportError as exc:
        raise MediaAnalysisError(
            "A análise real de vídeo exige MediaPipe e OpenCV, que não estão instalados neste "
            "ambiente. O vídeo enviado não foi analisado — o sistema não substitui sua gravação "
            "por uma sessão sintética.",
            remediation='Instale com: pip install "health-buddy[video]"',
        ) from exc

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise MediaAnalysisError(
            "Não foi possível abrir o vídeo enviado.",
            remediation="Envie MP4/MOV/WEBM com codec comum (H.264).",
        )

    src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    step = max(1, int(round(src_fps / target_fps)))

    frames: list[np.ndarray] = []
    detected = 0
    idx = 0
    pose = mp.solutions.pose.Pose(static_image_mode=False, model_complexity=1)
    try:
        while len(frames) < max_frames:
            ok, frame = cap.read()
            if not ok:
                break
            if idx % step == 0:
                res = pose.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                row = np.zeros((33, 4), dtype=float)
                if res.pose_landmarks:
                    detected += 1
                    for i, lm in enumerate(res.pose_landmarks.landmark):
                        row[i] = (lm.x, lm.y, lm.z, lm.visibility)
                frames.append(row)
            idx += 1
    finally:
        cap.release()
        pose.close()

    if not frames:
        raise MediaAnalysisError(
            "O vídeo não produziu quadros legíveis.",
            remediation="Verifique se o arquivo não está corrompido.",
        )
    if detected < max(5, int(0.2 * len(frames))):
        raise MediaAnalysisError(
            f"Nenhuma pessoa foi detectada de forma consistente no vídeo "
            f"({detected} de {len(frames)} quadros amostrados).",
            remediation=(
                "Enquadre o paciente por inteiro, de perfil ou de frente, com boa iluminação."
            ),
        )
    return np.asarray(frames)
