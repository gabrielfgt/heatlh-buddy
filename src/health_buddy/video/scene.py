"""Análise de cena do vídeo com YOLOv8 — quem e o que está no quadro.

Existe por dois motivos, e o segundo é o mais valioso:

1. **detecção de objetos** (requisito do PRD), no que os pesos COCO realmente
   sustentam: `person`, `bed`, `chair`, `couch`, `wheelchair`-like. Objeto clínico
   (bengala, andador, suporte de soro) **não** está nas classes COCO, e afirmar
   que está seria o mesmo overclaim que a invariante de integridade proíbe.

2. **invalidar a medição de pose quando ela não é confiável.** O MediaPipe Pose
   escolhe *um* sujeito por quadro, em silêncio. Se há duas pessoas na cena — o
   fisioterapeuta apoiando o paciente, um acompanhante entrando —, o ROM e a
   simetria podem ter sido calculados sobre corpos misturados. Detectar isso e
   dizer "esta medição é suspeita" vale mais do que reportar um número plausível.

Degradação declarada: sem `ultralytics` (ou sem os pesos disponíveis), a análise
de cena não roda e devolve um relatório vazio com aviso. A análise de pose segue
válida — ela não depende daqui.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from health_buddy.observability.logging import get_logger
from health_buddy.schemas import HealthEvent, Modality, Severity
from health_buddy.video.zone_monitor import Detection, Point, ROIMonitor, count_label

log = get_logger("video.scene")

#: Classes COCO que fazem sentido reportar num quarto/sala de reabilitação.
_RELEVANT = {"person", "bed", "chair", "couch", "bench", "dining table", "tv", "laptop", "bottle"}

#: Acima desta fração de quadros com 2+ pessoas, a pose deixa de ser confiável.
_MULTI_PERSON_FRACTION = 0.3

_COCO_LIMIT = (
    "detecção limitada às classes COCO do yolov8n — objetos clínicos (bengala, andador, "
    "suporte de soro) exigiriam fine-tune com dataset anotado"
)


@dataclass
class SceneReport:
    frames_sampled: int = 0
    max_persons: int = 0
    multi_person_frames: int = 0
    #: label COCO → em quantos quadros amostrados apareceu.
    objects: dict[str, int] = field(default_factory=dict)
    events: list[HealthEvent] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    provenance: str = ""
    ran: bool = False

    @property
    def pose_measurement_suspect(self) -> bool:
        """A pose pode ter misturado sujeitos — o número existe, a confiança não."""
        if not self.ran or not self.frames_sampled:
            return False
        return self.multi_person_frames / self.frames_sampled >= _MULTI_PERSON_FRACTION

    def as_dict(self) -> dict:
        return {
            "ran": self.ran,
            "frames_sampled": self.frames_sampled,
            "max_persons": self.max_persons,
            "multi_person_frames": self.multi_person_frames,
            "objects": self.objects,
            "suspect": self.pose_measurement_suspect,
            "provenance": self.provenance,
        }


def scene_available() -> bool:
    """True se `ultralytics` está instalado (os pesos são checados na execução)."""
    import importlib.util

    return importlib.util.find_spec("ultralytics") is not None


def analyze_detections(
    per_frame: list[list[Detection]],
    *,
    patient_id: str,
    timestamp: datetime | None = None,
    roi: list[Point] | None = None,
    roi_name: str = "zona_segura",
) -> SceneReport:
    """Parte pura: recebe detecções normalizadas por quadro e conclui.

    Separada da inferência de propósito — é onde a lógica clínica vive, e dá para
    testá-la sem pesos, sem GPU e sem rede.
    """
    ts = timestamp or datetime.now(timezone.utc)
    report = SceneReport(frames_sampled=len(per_frame), ran=True, provenance=_COCO_LIMIT)

    for dets in per_frame:
        people = count_label(dets, "person")
        report.max_persons = max(report.max_persons, people)
        if people >= 2:
            report.multi_person_frames += 1
        for label in {d.label for d in dets if d.label in _RELEVANT}:
            report.objects[label] = report.objects.get(label, 0) + 1

    if report.max_persons == 0 and report.frames_sampled:
        report.warnings.append(
            "Nenhuma pessoa detectada nos quadros amostrados pela detecção de objetos — "
            "o enquadramento pode estar prejudicando a análise."
        )

    if report.pose_measurement_suspect:
        report.events.append(
            HealthEvent(
                patient_id=patient_id,
                modality=Modality.VIDEO,
                timestamp=ts,
                event_type="multiplos_sujeitos_no_quadro",
                severity=Severity.MEDIUM,
                confidence=0.8,
                source="scene_detection",
                metrics={
                    "max_pessoas": report.max_persons,
                    "quadros_com_2+": report.multi_person_frames,
                    "quadros_amostrados": report.frames_sampled,
                },
                explanation=(
                    f"{report.max_persons} pessoas no quadro em "
                    f"{report.multi_person_frames}/{report.frames_sampled} quadros amostrados: "
                    "a pose considera um único sujeito, então ROM e simetria desta sessão são "
                    "SUSPEITOS e não devem ser lidos como medição do paciente"
                ),
            )
        )
        report.warnings.append(
            f"Detectadas até {report.max_persons} pessoas no quadro. A extração de pose acompanha "
            "apenas um sujeito, portanto as métricas de ROM/simetria desta sessão podem misturar "
            "corpos — regrave com o paciente sozinho no enquadramento."
        )

    if roi:
        monitor = ROIMonitor(roi, roi_name)
        for dets in per_frame:
            report.events.extend(
                monitor.check([d for d in dets if d.label == "person"], patient_id=patient_id, timestamp=ts)
            )

    return report


def analyze_scene(
    video_path: str,
    *,
    patient_id: str,
    weights: str = "yolov8n.pt",
    timestamp: datetime | None = None,
    roi: list[Point] | None = None,
    roi_name: str = "zona_segura",
    vid_stride: int = 15,
    max_frames: int = 12,
) -> SceneReport:
    """Roda a detecção sobre o vídeo real. Nunca levanta: degrada com aviso."""
    if not scene_available():
        return SceneReport(
            warnings=[
                "Detecção de objetos não executada: ultralytics não está instalado. "
                'A análise de pose abaixo é válida. Para ativar: pip install "health-buddy[video]".'
            ],
            provenance="não executada — ultralytics ausente",
        )
    from health_buddy.video.zone_monitor import detect_with_yolo

    try:
        per_frame = detect_with_yolo(
            video_path, weights, vid_stride=vid_stride, max_frames=max_frames
        )
    except Exception as exc:  # noqa: BLE001 - pesos ausentes/sem rede não derrubam a análise
        log.warning("deteccao_de_objetos_falhou", error=f"{type(exc).__name__}: {exc}")
        return SceneReport(
            warnings=[
                f"Detecção de objetos não executada ({type(exc).__name__}). A análise de pose "
                "abaixo é válida; apenas a checagem de cena está ausente."
            ],
            provenance=f"não executada — {type(exc).__name__}",
        )
    return analyze_detections(
        per_frame, patient_id=patient_id, timestamp=timestamp, roi=roi, roi_name=roi_name
    )
