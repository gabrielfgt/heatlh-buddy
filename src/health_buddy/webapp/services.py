"""Camada de serviço — prontuário do paciente com análises de IA vinculadas.

Duas regras estruturam este módulo:

1. **Persistência real.** Nada de estado de processo: pacientes, análises e fusão
   vivem no banco (`DATABASE_URL`), então sobrevivem ao restart e são
   compartilhados entre réplicas.

2. **Zero fabricação.** Mídia enviada pelo clínico é analisada de verdade ou
   **recusada com instrução**. Dado sintético só entra pelos fluxos de
   "analisar exemplo", sempre rotulados. Cada análise carrega `provenance`,
   dizendo componente por componente de onde o número veio.

O que degrada de forma aceitável (processando a entrada REAL com algoritmo mais
pobre) é declarado, não escondido: léxico local em vez de TA4H, relatório
determinístico em vez de LLM, transcrição ausente com aviso em vez de texto
inventado.
"""

from __future__ import annotations

import csv
import io
import math
import os
import tempfile
import zlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np

from health_buddy import capabilities
from health_buddy.alerting.factory import build_dispatcher
from health_buddy.audio.azure_speech import TranscriptSegment, mock_transcript
from health_buddy.audio.decode import decode_upload
from health_buddy.audio.pipeline import AudioAnalysisResult, analyze_audio as run_audio_pipeline
from health_buddy.audio.transcription import ENGINE_LABEL, TranscriptionResult, transcribe_consultation
from health_buddy.config import Settings, get_settings
from health_buddy.errors import MediaAnalysisError, ProviderUnavailable, UnsupportedMedia
from health_buddy.llm import analysis as narrate
from health_buddy.llm.client import llm_engine_label
from health_buddy.llm.report import build_report
from health_buddy.orchestrator.graph import HealthBuddyOrchestrator, OrchestratorContext
from health_buddy.prescriptions.nlp import ParsedPrescriptions, parse_prescription_history
from health_buddy.prescriptions.rules import Prescription
from health_buddy.prescriptions.rules import analyze_prescriptions as analyze_prescription_rules
from health_buddy.schemas import HealthEvent, VitalSample
from health_buddy.store.audit import AuditTrail
from health_buddy.store.event_store import EventStore
from health_buddy.store.repository import AnalysisRun, PatientRecord, PatientRepository
from health_buddy.synthetic.audio import generate_case as generate_voice
from health_buddy.synthetic.pose import generate_exercise
from health_buddy.synthetic.prescriptions import generate_prescription_history
from health_buddy.synthetic.vitals import generate_patient_vitals
from health_buddy.video.anomaly_rules import load_exercise
from health_buddy.video.scene import SceneReport, analyze_scene
from health_buddy.vitals.movement import (
    LANDMARK_STILL_THRESHOLD,
    activity_from_landmarks,
    monitor_activity_series,
)
from health_buddy.video.kinematics import joint_angle_series
from health_buddy.video.pipeline import analyze_landmarks
from health_buddy.video.pose_extractor import extract_landmarks
from health_buddy.video.rep_counter import count_reps
from health_buddy.vitals.stream_processor import StreamProcessor

# --------------------------------------------------------------------------- #
# Catálogos da interface
# --------------------------------------------------------------------------- #
EXERCISES = {"squat": "Agachamento", "arm_raise": "Elevação de braço"}
VIDEO_SEVERITIES = {
    "leve": ("Leve", dict(rom=82.0, asymmetry=0.08, tremor=0.0)),
    "moderado": ("Moderada", dict(rom=60.0, asymmetry=0.25, tremor=0.003)),
    "acentuado": ("Acentuada", dict(rom=42.0, asymmetry=0.45, tremor=0.006)),
}
AUDIO_SCENARIOS = {"altered": "Voz alterada (fadiga/dispneia)", "normal": "Voz normal"}
VITALS_SCENARIOS = {"deterioracao": "Paciente em deterioração", "estavel": "Paciente estável"}
RX_SCENARIOS = {"alterada": "Prescrição com anomalias", "estavel": "Prescrição sem anomalias"}

#: Janela do índice de atividade. 2 s: curto demais confunde pausa entre repetições
#: com imobilidade; longo demais dilui a pausa que interessa.
_ACTIVITY_WINDOW_S = 2.0

MODALITIES = {
    "video": "Vídeo", "audio": "Áudio", "vital": "Sinais vitais", "prescription": "Prescrições",
}
URL_MOD = {"video": "video", "audio": "audio", "vitais": "vital", "prescricoes": "prescription"}
MOD_URL = {"video": "video", "audio": "audio", "vital": "vitais", "prescription": "prescricoes"}

_DEMO_SEEDS = [
    ("João Pereira", 68, "M", "PRT-10442", "DPOC exacerbada — reabilitação respiratória"),
    ("Marina Alves", 57, "F", "PRT-10517", "Pós-AVC — fisioterapia motora"),
    ("Rita Gomes", 74, "F", "PRT-10620", "ICC — acompanhamento clínico"),
]


@dataclass
class VitalsTimeline:
    """Séries prontas para plotagem (espelha o `view` gravado no banco)."""

    times: list[str]
    hr: list[float]
    spo2: list[float]
    resp_rate: list[float]
    sbp: list[float]
    temperature: list[float]
    news2: list[int]
    peak_news2: int = 0
    n_alerts: int = 0
    latency_median_ms: float = 0.0

    @classmethod
    def empty(cls) -> VitalsTimeline:
        return cls([], [], [], [], [], [], [])

    def as_dict(self) -> dict[str, Any]:
        return {
            "times": self.times, "hr": self.hr, "spo2": self.spo2,
            "resp_rate": self.resp_rate, "sbp": self.sbp, "temperature": self.temperature,
            "news2": self.news2, "peak_news2": self.peak_news2,
            "n_alerts": self.n_alerts, "latency_median_ms": self.latency_median_ms,
        }


class AnalysisService:
    """Fachada usada pelos routers. Sem estado próprio além das conexões."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.repo = PatientRepository(self.settings)
        self.store = EventStore()
        self.audit = AuditTrail()
        self._orchestrator: HealthBuddyOrchestrator | None = None

    @property
    def orchestrator(self) -> HealthBuddyOrchestrator:
        """Grafo LangGraph compilado sob demanda (import pesado).

        O `dispatcher` é o que faz o alerta sair do processo: antes a webapp
        montava o contexto sem destinos, então o requisito de "alertar a equipe
        médica" só valia no `demo` da CLI.
        """
        if self._orchestrator is None:
            self._orchestrator = HealthBuddyOrchestrator(
                OrchestratorContext(
                    store=self.store,
                    audit=self.audit,
                    dispatcher=build_dispatcher(self.settings),
                )
            )
        return self._orchestrator

    # ==================================================================== CRUD
    def create_patient(self, **kw) -> PatientRecord:
        rec = self.repo.create_patient(**kw)
        self.audit.record(actor="cadastro", action="paciente_criado", patient_id=rec.id)
        return rec

    def get_patient(self, patient_id: str) -> PatientRecord | None:
        return self.repo.get_patient(patient_id)

    def list_patients(self) -> list[PatientRecord]:
        return self.repo.list_patients()

    def update_patient(self, patient_id: str, **fields) -> PatientRecord | None:
        rec = self.repo.update_patient(patient_id, **fields)
        if rec:
            self.audit.record(actor="cadastro", action="paciente_editado", patient_id=patient_id)
        return rec

    def delete_patient(self, patient_id: str) -> bool:
        ok = self.repo.delete_patient(patient_id)
        if ok:
            self.audit.record(actor="cadastro", action="paciente_excluido", patient_id=patient_id)
        return ok

    def seed_demo_patients(self) -> int:
        """Cria os pacientes de vitrine — só se habilitado e o banco estiver vazio."""
        if not self.settings.seed_demo_patients or self.repo.count_patients() > 0:
            return 0
        for name, age, sex, rec_no, reason in _DEMO_SEEDS:
            self.repo.create_patient(
                name=name, age=age, sex=sex, record_number=rec_no, reason=reason
            )
        return len(_DEMO_SEEDS)

    # =================================================================== VÍDEO
    def analyze_video(
        self,
        patient_id: str,
        *,
        source_kind: str,
        video_path: str | None = None,
        filename: str | None = None,
        exercise: str = "squat",
        severity: str = "moderado",
    ) -> AnalysisRun:
        """Analisa vídeo real (pose via MediaPipe) ou uma sessão de exemplo.

        `source_kind="upload"` exige extração de pose de verdade; sem MediaPipe,
        levanta `MediaAnalysisError` em vez de inventar uma sessão.
        """
        self._require_patient(patient_id)
        exercise = exercise if exercise in EXERCISES else "squat"
        cfg = load_exercise(exercise)

        if source_kind == "upload":
            if not video_path:
                raise MediaAnalysisError(
                    "Nenhum vídeo recebido.", remediation="Selecione um arquivo e envie novamente."
                )
            capabilities.require("video_pose", self.settings)
            landmarks = extract_landmarks(video_path, target_fps=cfg.fps)
            demo = False
            provenance = {
                "pose": "MediaPipe Pose sobre o vídeo enviado (medido)",
                "regras": f"limiares de '{exercise}' em config/exercises/{exercise}.yaml",
                "narrativa": llm_engine_label(),
            }
            engine = "MediaPipe Pose + regras YAML"
            subtitle = filename or "vídeo enviado"
        else:
            self._require_examples()
            _, preset = VIDEO_SEVERITIES.get(severity, VIDEO_SEVERITIES["moderado"])
            landmarks = generate_exercise(
                exercise, n_reps=6, fps=int(cfg.fps), seed=_seed_from(patient_id, severity), **preset
            )
            demo = True
            provenance = {
                "pose": "SESSÃO SINTÉTICA de demonstração (nenhum paciente real)",
                "regras": f"limiares de '{exercise}'",
                "narrativa": llm_engine_label(),
            }
            engine = "sessão de demonstração + regras YAML"
            subtitle = f"exemplo · {VIDEO_SEVERITIES.get(severity, ('',))[0]}"

        ts = datetime.now(timezone.utc)
        result = analyze_landmarks(landmarks, exercise=exercise, patient_id=patient_id, base_timestamp=ts)

        # Detecção de objetos: só sobre vídeo real, e serve principalmente para
        # dizer quando a pose NÃO é confiável (dois sujeitos no quadro).
        scene = SceneReport()
        if source_kind == "upload" and video_path:
            scene = analyze_scene(
                video_path, patient_id=patient_id, weights=self.settings.yolo_weights, timestamp=ts
            )
            provenance["objetos"] = scene.provenance
            if scene.pose_measurement_suspect:
                provenance["pose"] = (
                    "MediaPipe Pose sobre o vídeo enviado (medido) — MEDIÇÃO SUSPEITA: "
                    f"{scene.max_persons} pessoas no quadro"
                )

        # Padrões de movimentação medidos do próprio vídeo: deslocamento dos landmarks.
        activity = activity_from_landmarks(landmarks, fps=cfg.fps, window_s=_ACTIVITY_WINDOW_S)
        movement_events = monitor_activity_series(
            activity, patient_id,
            base_timestamp=ts, step=timedelta(seconds=_ACTIVITY_WINDOW_S),
            threshold=LANDMARK_STILL_THRESHOLD, unit="fração de quadro/s",
            context="sessão", immobility_windows=5,
        )
        provenance["movimentação"] = (
            f"índice de atividade medido do deslocamento dos landmarks "
            f"(janelas de {_ACTIVITY_WINDOW_S:g}s; limiar heurístico, sem calibração clínica)"
        )

        events = [*result.events, *scene.events, *movement_events]
        ai = narrate.video_analysis(result, exercise_label=EXERCISES[exercise], demo=demo)

        target = "left_knee" if exercise == "squat" else "left_shoulder"
        mirror = "right_knee" if exercise == "squat" else "right_shoulder"
        angle_target = [float(v) for v in joint_angle_series(landmarks, target)]
        angle_mirror = [float(v) for v in joint_angle_series(landmarks, mirror)]
        reps = count_reps(angle_target, fps=cfg.fps)

        view = {
            "exercise": exercise,
            "kpis": {
                "reps": result.reps,
                "rom_mean": _clean(result.rom_mean),
                "rom_min": _clean(result.rom_min),
                "symmetry": _clean(result.symmetry),
                "peak_velocity": _clean(result.peak_velocity),
            },
            "angle": {
                "target": angle_target, "mirror": angle_mirror,
                "target_name": target, "mirror_name": mirror,
            },
            "rep_indices": [int(i) for i in reps.rep_indices],
            "metrics": result.metrics,
            "scene": scene.as_dict(),
            "activity": [float(v) for v in activity],
            "activity_window_s": _ACTIVITY_WINDOW_S,
            "warnings": scene.warnings,
        }
        return self._persist(
            patient_id, modality="video", title=EXERCISES[exercise], subtitle=subtitle,
            source_kind=source_kind, demo=demo, engine=engine, events=events,
            ai_analysis=ai, view=view, provenance=provenance,
            arrays={"landmarks": np.asarray(landmarks, dtype=np.float32)}, created_at=ts,
        )

    # =================================================================== ÁUDIO
    def analyze_audio(
        self,
        patient_id: str,
        *,
        source_kind: str,
        file_bytes: bytes | None = None,
        filename: str | None = None,
        scenario: str = "altered",
    ) -> AnalysisRun:
        """Analisa áudio real (biomarcadores medidos + transcrição) ou um exemplo.

        Áudio real indecodificável ⇒ erro. Transcrição indisponível ⇒ a análise
        segue com os biomarcadores REAIS e um aviso explícito na proveniência —
        nunca com transcrição sintética.
        """
        self._require_patient(patient_id)
        scenario = scenario if scenario in AUDIO_SCENARIOS else "altered"
        warnings: list[str] = []

        if source_kind in {"upload", "record"}:
            if not file_bytes:
                raise MediaAnalysisError(
                    "Nenhum áudio recebido.",
                    remediation="Grave pelo microfone ou selecione um arquivo.",
                )
            waveform, sr = self._decode_audio(file_bytes, filename)
            transcription, warn = self._transcribe_real(file_bytes, filename)
            warnings += warn
            demo = False
            waveform_prov = (
                f"waveform decodificada do arquivo enviado ({filename or 'gravação'}), "
                f"{len(waveform) / sr:.1f}s @ {sr} Hz (medido)"
            )
            title = "Consulta gravada" if source_kind == "record" else (filename or "Áudio enviado")
            subtitle = f"{len(waveform) / sr:.0f}s de áudio real"
        else:
            self._require_examples()
            preset = "alterada" if scenario == "altered" else "normal"
            waveform = generate_voice(preset, seed=_seed_from(patient_id, scenario))
            sr = 16000
            transcription = TranscriptionResult(
                segments=mock_transcript(scenario), engine="mock", diarized=True
            )
            demo = True
            waveform_prov = "VOZ SINTÉTICA de demonstração (nenhum paciente real)"
            title = "Consulta (exemplo)"
            subtitle = AUDIO_SCENARIOS[scenario]

        ts = datetime.now(timezone.utc)
        result = run_audio_pipeline(
            waveform, sr=sr, patient_id=patient_id,
            transcript=transcription.segments, base_timestamp=ts,
        )
        ai = narrate.audio_analysis(result, engine=transcription.engine, diarized=transcription.diarized)

        provenance = {
            "áudio": waveform_prov,
            "transcrição": transcription.label,
            "nlp clínico": result.nlp_provider,
            "biomarcadores": (
                "medidos da waveform (NumPy/SciPy)"
                if result.features.reliable
                else "quadros vozeados insuficientes — jitter/shimmer/HNR NÃO confiáveis"
            ),
            "narrativa": llm_engine_label(),
        }
        view = {
            "scenario": scenario,
            "sr": sr,
            "diarized": transcription.diarized,
            "transcript_engine": transcription.engine,
            "transcript": [s.as_dict() for s in transcription.segments],
            "critical_terms": result.critical_terms,
            "entities": [e.as_dict() for e in result.entities],
            "sentiment": result.sentiment,
            "features": result.features.as_dict(),
            "biomarkers": _audio_biomarkers(result),
            "warnings": warnings,
        }
        engine = ENGINE_LABEL.get(transcription.engine, transcription.engine)
        return self._persist(
            patient_id, modality="audio", title=title, subtitle=subtitle,
            source_kind=source_kind, demo=demo, engine=engine, events=result.events,
            ai_analysis=ai, view=view, provenance=provenance,
            arrays={"waveform": np.asarray(waveform, dtype=np.float32)}, created_at=ts,
        )

    def _decode_audio(self, file_bytes: bytes, filename: str | None) -> tuple[np.ndarray, int]:
        try:
            return decode_upload(file_bytes, filename or "audio.wav")
        except UnsupportedMedia:
            raise
        except Exception as exc:  # qualquer falha de decode vira erro claro
            raise UnsupportedMedia(
                f"Não foi possível decodificar '{filename or 'o áudio enviado'}'.",
                remediation=(
                    "Envie WAV PCM (sempre suportado) ou instale o extra de codecs: "
                    'pip install "health-buddy[audio]"'
                ),
            ) from exc

    def _transcribe_real(
        self, file_bytes: bytes, filename: str | None
    ) -> tuple[TranscriptionResult, list[str]]:
        """Transcreve o arquivo real. Falha de provedor degrada com aviso, não com mock."""
        suffix = os.path.splitext(filename or "")[1] or ".wav"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(file_bytes)
            path = tmp.name
        try:
            return transcribe_consultation(audio_path=path, allow_mock=False), []
        except (MediaAnalysisError, ProviderUnavailable) as exc:
            # Os biomarcadores acústicos seguem válidos: são medidos da waveform real.
            return (
                TranscriptionResult(segments=[], engine="off", diarized=False),
                [
                    f"Transcrição não realizada: {exc}. Os biomarcadores vocais abaixo são "
                    "medidos do áudio real; apenas a análise do conteúdo falado está ausente."
                ],
            )
        finally:
            os.unlink(path)

    # =================================================================== VITAIS
    def analyze_vitals(
        self,
        patient_id: str,
        *,
        source_kind: str,
        csv_bytes: bytes | None = None,
        scenario: str = "deterioracao",
    ) -> AnalysisRun:
        self._require_patient(patient_id)
        # A proveniência declara as camadas REALMENTE usadas, não as pretendidas.
        ml_on = capabilities.report(self.settings).is_ok("stream_ml")
        layers = "NEWS2 (RCP 2017) + z robusto MAD/EWMA/Hampel" + (
            " + HalfSpaceTrees (ML online)" if ml_on else " — sem camada de ML (river ausente)"
        )

        if source_kind == "csv":
            if not csv_bytes:
                raise MediaAnalysisError(
                    "Nenhum CSV recebido.", remediation="Selecione o arquivo e envie novamente."
                )
            samples, activity = self._parse_vitals_csv(csv_bytes, patient_id)
            demo = False
            provenance = {
                "amostras": f"{len(samples)} linhas do CSV enviado (medido)",
                "detecção": layers,
                "narrativa": llm_engine_label(),
            }
            title, subtitle = "Sinais vitais (CSV)", f"{len(samples)} amostras reais"
        else:
            self._require_examples()
            activity = []
            deteriorating = scenario != "estavel"
            samples = generate_patient_vitals(
                patient_id, n=120,
                deteriorate_from=int(120 * 0.55) if deteriorating else None,
                seed=_seed_from(patient_id, scenario),
            )
            demo = True
            provenance = {
                "amostras": "SÉRIE SINTÉTICA de demonstração (nenhum paciente real)",
                "detecção": layers,
                "narrativa": llm_engine_label(),
            }
            title = "Stream de sinais vitais"
            subtitle = VITALS_SCENARIOS.get(scenario, scenario)

        timeline, events = self._run_vitals(samples)

        # Padrão de movimentação, quando o CSV traz a coluna (sensor de leito/actigrafia).
        measured_activity = [a for a in activity if a is not None]
        if measured_activity:
            step = (
                (samples[1].timestamp - samples[0].timestamp)
                if len(samples) > 1
                else timedelta(minutes=1)
            )
            events = [
                *events,
                *monitor_activity_series(
                    activity, patient_id,
                    base_timestamp=samples[0].timestamp, step=step,
                    threshold=1.0, unit="eventos/janela", context="internação",
                ),
            ]
            provenance["movimentação"] = (
                f"coluna 'activity' do CSV — {len(measured_activity)} janelas medidas "
                "(baseline robusto por paciente; limiar heurístico)"
            )

        current = timeline.news2[-1] if timeline.news2 else 0
        ai = narrate.vitals_analysis(
            peak_news2=timeline.peak_news2, current_news2=current, events=events,
            latency_ms=timeline.latency_median_ms, n_samples=len(samples),
            n_alerts=timeline.n_alerts,
        )
        view = {
            "timeline": timeline.as_dict(),
            "current_news2": current,
            "samples": [s.model_dump(mode="json") for s in samples],
        }
        if not ml_on:
            view["warnings"] = [
                "river não instalado: a camada de ML online está desligada; a detecção usou "
                "NEWS2 + estatística robusta (2 das 3 camadas)."
            ]
        return self._persist(
            patient_id, modality="vital", title=title, subtitle=subtitle,
            source_kind=source_kind, demo=demo,
            engine="NEWS2 + estatística robusta + ML online", events=events,
            ai_analysis=ai, view=view, provenance=provenance, arrays=None,
        )

    # ============================================================== PRESCRIÇÕES
    def analyze_prescriptions(
        self,
        patient_id: str,
        *,
        source_kind: str,
        text: str | None = None,
        scenario: str = "alterada",
    ) -> AnalysisRun:
        """Evolução de prescrições — o requisito que existia no grafo e não na UI.

        O nó `prescription_analyzer` sempre esteve no LangGraph lendo
        `bundle["prescriptions"]`; nada preenchia essa chave, então ele nunca
        disparava. Aqui a modalidade passa a existir de fato.
        """
        self._require_patient(patient_id)
        ts = datetime.now(timezone.utc)

        if source_kind == "texto":
            raw = (text or "").strip()
            if not raw:
                raise MediaAnalysisError(
                    "Nenhuma prescrição recebida.",
                    remediation="Cole o histórico, uma prescrição por linha "
                    "(ex.: '2026-07-01 furosemida 40mg 1x/dia').",
                )
            parsed = parse_prescription_history(raw, patient_id, default_timestamp=ts)
            if not parsed.items:
                raise MediaAnalysisError(
                    "Nenhum medicamento foi reconhecido no texto enviado, então não há o que "
                    "analisar. O sistema não substitui a prescrição do paciente por um histórico "
                    "de demonstração.",
                    remediation="Use uma linha por item com fármaco e dose. Para ampliar o "
                    "reconhecimento, configure AZURE_LANGUAGE_ENDPOINT + AZURE_LANGUAGE_KEY (TA4H).",
                )
            history = parsed.items
            demo = False
            provenance = {
                "prescrições": f"texto enviado — {len(history)} de {parsed.total_lines} linhas "
                f"reconhecidas (extraído)",
                "extração": parsed.nlp_label,
                "regras": "salto de dose, teto diário, duplicidade terapêutica e interações "
                "(determinísticas, léxico ilustrativo de MVP)",
                "narrativa": llm_engine_label(),
            }
            title = "Evolução de prescrições"
            subtitle = f"{len(history)} itens reais"
        else:
            self._require_examples()
            parsed = ParsedPrescriptions(nlp_label="não aplicável (histórico sintético)")
            history = generate_prescription_history(patient_id, anomalous=scenario != "estavel")
            demo = True
            provenance = {
                "prescrições": "HISTÓRICO SINTÉTICO de demonstração (nenhum paciente real)",
                "extração": "não aplicável — os itens já vêm estruturados",
                "regras": "salto de dose, teto diário, duplicidade terapêutica e interações",
                "narrativa": llm_engine_label(),
            }
            title = "Evolução de prescrições"
            subtitle = RX_SCENARIOS.get(scenario, scenario)

        events = analyze_prescription_rules(history, patient_id=patient_id)
        ai = narrate.prescription_analysis(
            history, events, nlp_label=parsed.nlp_label, unparsed=parsed.unparsed, demo=demo
        )
        # O que não foi lido é aviso na tela, não nota de rodapé: "0 anomalias" numa
        # linha ilegível não é segurança, é ausência de análise.
        warnings = []
        if parsed.unparsed:
            warnings.append(
                f"{len(parsed.unparsed)} linha(s) não foram reconhecidas e ficaram FORA da "
                f"análise: {'; '.join(parsed.unparsed[:3])}"
                + ("…" if len(parsed.unparsed) > 3 else "")
                + " — não há conclusão sobre elas."
            )
        warnings.extend(parsed.notes[:3])

        view = {
            "scenario": scenario,
            "history": [
                {
                    "date": rx.timestamp.date().isoformat() if rx.timestamp else "—",
                    "drug": rx.drug,
                    "dose_mg": rx.dose_mg,
                    "frequency": rx.frequency,
                    "daily_mg": rx.daily_mg(),
                    "raw_text": rx.raw_text,
                }
                for rx in history
            ],
            "unparsed": parsed.unparsed,
            "notes": parsed.notes,
            "warnings": warnings,
        }
        return self._persist(
            patient_id, modality="prescription", title=title, subtitle=subtitle,
            source_kind=source_kind, demo=demo,
            engine=f"regras determinísticas · {parsed.nlp_label}", events=events,
            ai_analysis=ai, view=view, provenance=provenance, arrays=None, created_at=ts,
        )

    def _run_vitals(self, samples: list[VitalSample]) -> tuple[VitalsTimeline, list[HealthEvent]]:
        from health_buddy.orchestrator.nodes import reduce_vital_events

        alerts: list[Any] = []
        processor = StreamProcessor(on_alert=alerts.append)
        latencies: list[float] = []
        tl = VitalsTimeline.empty()
        peak = 0
        for s in samples:
            r = processor.process(s)
            latencies.append(r.latency_ms)
            peak = max(peak, r.news2.total)
            tl.times.append(s.timestamp.strftime("%H:%M"))
            tl.hr.append(s.hr)
            tl.spo2.append(s.spo2)
            tl.resp_rate.append(s.resp_rate)
            tl.sbp.append(s.sbp)
            tl.temperature.append(s.temperature)
            tl.news2.append(r.news2.total)
        tl.peak_news2 = peak
        tl.n_alerts = len(alerts)
        ordered = sorted(latencies)
        tl.latency_median_ms = ordered[len(ordered) // 2] if ordered else 0.0

        events: list[HealthEvent] = []
        if alerts:
            worst = max(alerts, key=lambda a: (a.band.rank, a.risk_score.score))
            events = reduce_vital_events(worst.risk_score.triggering_events)
        return tl, events

    def _parse_vitals_csv(
        self, data: bytes, patient_id: str
    ) -> tuple[list[VitalSample], list[float | None]]:
        """Devolve as amostras e, em paralelo, a coluna opcional de atividade.

        `activity` (sensor de leito/actigrafia) é o que permite monitorar padrão de
        movimentação na internação — ver `vitals/movement.py`.
        """
        text = data.decode("utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise MediaAnalysisError("CSV vazio ou sem cabeçalho.")
        alias = {
            "hr": "hr", "fc": "hr", "heart_rate": "hr", "pulse": "hr",
            "spo2": "spo2", "sat": "spo2", "saturacao": "spo2",
            "rr": "resp_rate", "fr": "resp_rate", "resp_rate": "resp_rate", "resp": "resp_rate",
            "sbp": "sbp", "pas": "sbp", "systolic": "sbp",
            "dbp": "dbp", "pad": "dbp", "diastolic": "dbp",
            "temp": "temperature", "temperature": "temperature", "t": "temperature",
            "consciousness": "consciousness", "avpu": "consciousness",
            "o2": "supplemental_o2", "supplemental_o2": "supplemental_o2",
            "ts": "timestamp", "timestamp": "timestamp", "time": "timestamp", "hora": "timestamp",
            "activity": "activity", "atividade": "activity", "movement": "activity",
            "movimento": "activity",
        }
        cols = {c: alias.get((c or "").strip().lower()) for c in reader.fieldnames}
        if not any(v in {"hr", "spo2", "resp_rate", "sbp", "temperature"} for v in cols.values()):
            raise MediaAnalysisError(
                "Nenhuma coluna de sinal reconhecida no CSV.",
                remediation="Use cabeçalhos como: timestamp, hr, spo2, resp_rate, sbp, temperature.",
            )

        def num(row: dict, key: str) -> float | None:
            for col, mapped in cols.items():
                if mapped == key and (row.get(col) or "").strip():
                    try:
                        return float(str(row[col]).replace(",", "."))
                    except ValueError:
                        return None
            return None

        max_rows = self.settings.max_csv_rows
        base = datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc)
        samples: list[VitalSample] = []
        activity: list[float | None] = []
        for i, row in enumerate(reader):
            if i >= max_rows:
                # Truncar em silêncio faria o painel afirmar cobertura que não teve.
                raise MediaAnalysisError(
                    f"O CSV excede o limite de {max_rows} linhas por análise.",
                    remediation="Divida o arquivo por período ou aumente MAX_CSV_ROWS.",
                )
            ts = base + timedelta(minutes=i)
            for col, mapped in cols.items():
                if mapped == "timestamp" and (row.get(col) or "").strip():
                    parsed = _parse_ts(row[col])
                    if parsed:
                        ts = parsed
                    break
            o2_raw = ""
            for col, mapped in cols.items():
                if mapped == "supplemental_o2":
                    o2_raw = (row.get(col) or "").strip().lower()
            samples.append(
                VitalSample(
                    patient_id=patient_id, timestamp=ts,
                    hr=num(row, "hr"), spo2=num(row, "spo2"), resp_rate=num(row, "resp_rate"),
                    sbp=num(row, "sbp"), dbp=num(row, "dbp"), temperature=num(row, "temperature"),
                    supplemental_o2=o2_raw in {"1", "true", "sim", "yes", "y"},
                )
            )
            activity.append(num(row, "activity"))
        if not samples:
            raise MediaAnalysisError("Nenhuma linha de dados no CSV.")
        order = sorted(range(len(samples)), key=lambda i: samples[i].timestamp)
        return [samples[i] for i in order], [activity[i] for i in order]

    # ==================================================================== FUSÃO
    def fuse(self, patient_id: str, human_decision: str | None = None) -> dict[str, Any] | None:
        """Reconstrói o bundle a partir das análises PERSISTIDAS e roda o grafo."""
        rec = self._require_patient(patient_id)
        if not rec.runs:
            return None

        bundle: dict[str, Any] = {"patient_id": patient_id}
        sources: list[str] = []

        vital = rec.runs.get("vital")
        if vital:
            bundle["vitals"] = [
                VitalSample.model_validate(s) for s in vital.view.get("samples", [])
            ]
            sources.append("vital" + (" (demo)" if vital.demo else ""))

        video = rec.runs.get("video")
        if video and "landmarks" in video.arrays:
            bundle["video_landmarks"] = video.arrays["landmarks"]
            bundle["video_exercise"] = video.view.get("exercise", "squat")
            sources.append("video" + (" (demo)" if video.demo else ""))

        audio = rec.runs.get("audio")
        if audio and "waveform" in audio.arrays:
            bundle["audio"] = {
                "waveform": audio.arrays["waveform"],
                "sr": audio.view.get("sr", 16000),
                "transcript": [
                    TranscriptSegment.from_dict(d) for d in audio.view.get("transcript", [])
                ],
            }
            sources.append("audio" + (" (demo)" if audio.demo else ""))

        rx = rec.runs.get("prescription")
        if rx:
            # Reconstrói os `Prescription` a partir do que foi persistido: é isso que
            # finalmente alimenta `bundle["prescriptions"]` e faz o nó do grafo disparar.
            bundle["prescriptions"] = [
                Prescription(
                    patient_id=patient_id,
                    drug=item["drug"],
                    dose_mg=item.get("dose_mg") or 0.0,
                    frequency=item.get("frequency") or "1x/dia",
                    timestamp=_parse_ts(item.get("date") or "") or rx.created_at,
                    raw_text=item.get("raw_text") or "",
                )
                for item in rx.view.get("history", [])
            ]
            sources.append("prescription" + (" (demo)" if rx.demo else ""))

        final = self.orchestrator.run(bundle, human_decision=human_decision)
        events = final.get("events", [])
        risk = final.get("risk")
        triage = final.get("triage")
        report = final.get("report") or (
            build_report(patient_id, risk, events, triage, final.get("rag_docs", []))
            if risk is not None and triage is not None
            else ""
        )

        alert = final.get("alert")
        band = final.get("band") or (risk.band.value if risk is not None else "green")
        # Prova de entrega: `alert_configured=False` + banda de alerta significa que
        # ninguém foi avisado, e a tela precisa dizer isso em vez de só "alerta aberto".
        deliveries = final.get("deliveries", [])
        payload = {
            "band": band,
            "deliveries": deliveries,
            "notified": any(d.get("status") == "delivered" for d in deliveries),
            "alerting_configured": self.settings.alerting_configured,
            "risk": risk.model_dump(mode="json") if risk is not None else None,
            "triage": triage.model_dump(mode="json") if triage is not None else None,
            "alert": alert.model_dump(mode="json") if alert is not None else None,
            "report": report,
            "modalities": rec.modalities,
            "sources": sources,
            "any_demo": any(r.demo for r in rec.runs.values()),
            "guardrail_ok": final.get("guardrail_ok", True),
            "guardrail_issues": final.get("guardrail_issues", []),
            "finalized": final.get("finalized", False),
            "status": alert.status if alert is not None else None,
            "llm": llm_engine_label(),
        }
        self.repo.save_fusion(patient_id, band, payload)
        self.audit.record(
            actor="fusao", action="fusao_executada", patient_id=patient_id,
            payload={"band": band, "modalidades": rec.modalities, "contem_demo": payload["any_demo"]},
        )
        return payload

    def get_fusion(self, patient_id: str) -> dict[str, Any] | None:
        return self.repo.get_fusion(patient_id)

    def apply_decision(
        self, patient_id: str, decision: str, reason: str | None = None
    ) -> dict[str, Any] | None:
        diag = self.repo.get_fusion(patient_id)
        if not diag or not diag.get("alert"):
            return diag
        status = {
            "approve": "acknowledged", "acknowledge": "acknowledged",
            "dismiss": "resolved", "forward": "forwarded",
        }.get(decision)
        if status:
            diag["alert"]["status"] = status
            diag["status"] = status
        diag["finalized"] = decision != "reopen"
        self.repo.save_fusion(patient_id, diag["band"], diag)
        self.audit.record(
            actor="médico", action=f"hitl_{decision}", patient_id=patient_id,
            payload={"status": diag.get("status"), "reason": reason},
        )
        return diag

    # ================================================================ internos
    def _require_patient(self, patient_id: str) -> PatientRecord:
        rec = self.repo.get_patient(patient_id)
        if rec is None:
            raise KeyError(patient_id)
        return rec

    def _require_examples(self) -> None:
        if not self.settings.allow_synthetic_examples:
            raise MediaAnalysisError(
                "As análises de exemplo (dados sintéticos) estão desabilitadas nesta instalação.",
                remediation="Envie mídia real do paciente, ou defina ALLOW_SYNTHETIC_EXAMPLES=true.",
            )

    def _persist(
        self, patient_id: str, *, modality: str, events: list[HealthEvent], **kw
    ) -> AnalysisRun:
        run = self.repo.save_run(patient_id, modality=modality, events=events, **kw)
        self.store.extend(events)  # fronteira canônica de fusão
        self.audit.record(
            actor="analista", action=f"analise_{modality}", patient_id=patient_id,
            payload={
                "run_id": run.id, "origem": run.source_kind,
                "demo": run.demo, "n_eventos": len(events),
                "proveniencia": run.provenance,
            },
        )
        return run


# --------------------------------------------------------------------------- #
# Auxiliares
# --------------------------------------------------------------------------- #
def _seed_from(patient_id: str, salt: str) -> int:
    """Seed determinística por (paciente, cenário) — exemplos reproduzíveis."""
    return zlib.crc32(f"{patient_id}:{salt}".encode()) % 100_000


def _clean(value: float | None) -> float | None:
    """NaN/inf não são JSON válido — viram None e a UI mostra '—'."""
    if value is None:
        return None
    f = float(value)
    return round(f, 4) if math.isfinite(f) else None


def _parse_ts(value: str) -> datetime | None:
    value = (value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%H:%M:%S", "%H:%M"):
        try:
            dt = datetime.strptime(value, fmt)  # noqa: DTZ007 - tz aplicada abaixo
        except ValueError:
            continue
        if dt.year == 1900:
            dt = dt.replace(year=2026, month=1, day=1)
        return dt.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _audio_biomarkers(result: AudioAnalysisResult) -> list[dict[str, Any]]:
    f = result.features
    return [
        {"label": "Jitter", "value": f"{f.jitter_local * 100:.2f} %", "ref": "< 0,60 %",
         "flag": f.jitter_local > 0.006},
        {"label": "Shimmer", "value": f"{f.shimmer_local * 100:.1f} %", "ref": "< 6,0 %",
         "flag": f.shimmer_local > 0.06},
        {"label": "HNR", "value": f"{f.hnr_db:.1f} dB", "ref": "> 5,0 dB", "flag": f.hnr_db < 5.0},
        {"label": "CPPS", "value": f"{f.cpps:.2f}", "ref": "> 1,4", "flag": f.cpps < 1.4},
        {"label": "F0 média", "value": f"{f.f0_mean:.0f} Hz", "ref": "—", "flag": False},
        {"label": "Pausas", "value": f"{f.n_pauses} ({f.pause_ratio * 100:.0f}%)", "ref": "< 20%",
         "flag": f.pause_ratio > 0.20},
    ]


# Instância única por processo — sem estado além das conexões de banco.
REGISTRY = AnalysisService()
