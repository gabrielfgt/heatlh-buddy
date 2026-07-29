"""Extração e anotação de frames-chave para as evidências dos eventos (OpenCV opc.).

Sem OpenCV, retorna apenas os índices de frame planejados (o resto do pipeline não
depende da imagem em si).
"""

from __future__ import annotations

from pathlib import Path


def extract_keyframes(
    video_path: str, frame_indices: list[int], out_dir: str | Path
) -> list[str]:  # pragma: no cover
    """Salva os frames indicados como PNG anotado. Requer o extra [video]."""
    try:
        import cv2
    except ImportError as exc:
        raise RuntimeError("opencv não instalado (extra [video]).") from exc

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(video_path)
    paths: list[str] = []
    wanted = set(frame_indices)
    idx = 0
    while wanted:
        ok, frame = cap.read()
        if not ok:
            break
        if idx in wanted:
            p = out / f"keyframe_{idx:05d}.png"
            cv2.imwrite(str(p), frame)
            paths.append(str(p))
            wanted.discard(idx)
        idx += 1
    cap.release()
    return paths
