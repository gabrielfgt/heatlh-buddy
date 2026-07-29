"""Monitor de zona crítica + adapter de detecção de objetos (YOLOv8).

A GEOMETRIA (interseção detecção × polígono de ROI) é pura e testável. A detecção
de objetos (YOLOv8, classes COCO) é opcional e fica atrás de um adapter.

**Unidade — a armadilha deste módulo.** Os polígonos de ROI são declarados em
coordenadas **normalizadas** `0..1` (como os landmarks do MediaPipe), enquanto o
YOLO devolve bbox em **pixels**. Ligar um no outro sem converter produz um monitor
que nunca dispara: falso-negativo silencioso, indistinguível de "nenhuma anomalia".
Por isso `detect_with_yolo` normaliza antes de devolver, e `Detection` documenta
que vive no espaço normalizado.

Honestidade declarada: pesos COCO NÃO detectam objeto clínico (bengala, andador,
suporte de soro, instrumento cirúrgico). O que dá para afirmar com `yolov8n.pt` é
`person` (e daí a contagem de sujeitos no quadro) e mobiliário como `bed`/`chair`.
O caminho de produção é fine-tune em dataset anotado — ver docs/relatorio_tecnico.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from health_buddy.schemas import HealthEvent, Modality, Severity

Point = tuple[float, float]
BBox = tuple[float, float, float, float]  # x1, y1, x2, y2


def point_in_polygon(x: float, y: float, poly: list[Point]) -> bool:
    """Ray casting."""
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def bbox_intersects_polygon(bbox: BBox, poly: list[Point]) -> bool:
    x1, y1, x2, y2 = bbox
    corners = [(x1, y1), (x2, y1), (x2, y2), (x1, y2), ((x1 + x2) / 2, (y1 + y2) / 2)]
    if any(point_in_polygon(cx, cy, poly) for cx, cy in corners):
        return True
    # ou algum vértice do polígono dentro do bbox
    return any(x1 <= px <= x2 and y1 <= py <= y2 for px, py in poly)


@dataclass
class Detection:
    """Objeto detectado. `bbox` em coordenadas **normalizadas** `0..1`."""

    label: str
    bbox: BBox
    confidence: float = 1.0


def normalize_bbox(bbox: BBox, width: float, height: float) -> BBox:
    """Converte bbox em pixels para o espaço normalizado do `ROIMonitor`."""
    w = float(width) or 1.0
    h = float(height) or 1.0
    x1, y1, x2, y2 = bbox
    return (x1 / w, y1 / h, x2 / w, y2 / h)


def count_label(detections: list[Detection], label: str = "person", min_confidence: float = 0.5) -> int:
    return sum(1 for d in detections if d.label == label and d.confidence >= min_confidence)


class ROIMonitor:
    def __init__(self, polygon: list[Point], roi_name: str = "zona_esteril") -> None:
        self.polygon = polygon
        self.roi_name = roi_name

    def check(
        self,
        detections: list[Detection],
        patient_id: str = "procedimento",
        timestamp: datetime | None = None,
    ) -> list[HealthEvent]:
        ts = timestamp or datetime.now(timezone.utc)
        events: list[HealthEvent] = []
        for det in detections:
            if bbox_intersects_polygon(det.bbox, self.polygon):
                events.append(
                    HealthEvent(
                        patient_id=patient_id,
                        modality=Modality.VIDEO,
                        timestamp=ts,
                        event_type="invasao_zona_critica",
                        severity=Severity.HIGH,
                        confidence=det.confidence,
                        source="zone_monitor",
                        metrics={"label": det.label, "roi": self.roi_name, "bbox": list(det.bbox)},
                        explanation=f"'{det.label}' invadiu a zona crítica '{self.roi_name}'",
                    )
                )
        return events


def detect_with_yolo(
    video_path: str,
    model_name: str = "yolov8n.pt",
    *,
    vid_stride: int = 15,
    max_frames: int = 12,
) -> list[list[Detection]]:  # pragma: no cover - requer o extra [video] e pesos
    """Roda YOLOv8 em quadros AMOSTRADOS do vídeo, devolvendo bbox normalizada.

    `vid_stride` faz a inferência pular quadros (30 fps × 60 s são 1800 quadros —
    inferir em todos dentro de um request não é viável). `max_frames` limita o
    total de quadros inferidos por sessão.
    """
    try:
        from ultralytics import YOLO
    except ImportError as exc:
        raise RuntimeError(
            "ultralytics não instalado. Use `pip install health-buddy[video]` "
            "ou forneça detecções manualmente."
        ) from exc

    model = YOLO(model_name)
    per_frame: list[list[Detection]] = []
    for result in model(video_path, stream=True, verbose=False, vid_stride=max(1, vid_stride)):
        height, width = result.orig_shape  # (h, w) em pixels
        dets = []
        for box in result.boxes:
            label = result.names.get(int(box.cls[0]), str(int(box.cls[0])))
            pixels = tuple(float(v) for v in box.xyxy[0])
            dets.append(
                Detection(
                    label=label,
                    bbox=normalize_bbox(pixels, width, height),
                    confidence=float(box.conf[0]),
                )
            )
        per_frame.append(dets)
        if len(per_frame) >= max_frames:
            break
    return per_frame
