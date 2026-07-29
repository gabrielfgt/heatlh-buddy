"""Pipeline batch de análise de áudio de consulta.

Fluxo: (waveform do paciente) → biomarcadores acústicos + transcrição (Azure) +
entidades clínicas (TA4H) → HealthEvent. Todos os achados vocais são SINAIS
EXPLORATÓRIOS, não diagnósticos — a severidade reflete isso.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np

from health_buddy.audio.acoustic_features import AcousticFeatures, extract_features
from health_buddy.audio.azure_speech import TranscriptSegment, patient_text
from health_buddy.nlp.azure_language import AzureLanguageAdapter, ClinicalEntity
from health_buddy.schemas import HealthEvent, Modality, Severity
from health_buddy.store.event_store import EventStore


@dataclass
class AudioThresholds:
    # Calibrados sobre sinal sintético; requerem validação clínica (ver relatório).
    jitter_max: float = 0.006
    shimmer_max: float = 0.06
    hnr_min: float = 5.0
    pause_ratio_max: float = 0.20
    cpps_min: float = 1.4


@dataclass
class AudioAnalysisResult:
    patient_id: str
    features: AcousticFeatures
    transcript: list[TranscriptSegment] = field(default_factory=list)
    entities: list[ClinicalEntity] = field(default_factory=list)
    critical_terms: list[str] = field(default_factory=list)
    sentiment: str = "neutral"
    events: list[HealthEvent] = field(default_factory=list)
    nlp_provider: str = ""

    def transcript_text(self) -> str:
        return "\n".join(f"[{s.speaker}] {s.text}" for s in self.transcript)


_DISCLAIMER = " (sinal exploratório — requer validação clínica, não é diagnóstico)"


def analyze_audio(
    waveform: np.ndarray,
    sr: int = 16000,
    patient_id: str = "unknown",
    audio_path: str | None = None,
    base_timestamp: datetime | None = None,
    thresholds: AudioThresholds | None = None,
    sustained_vowel: np.ndarray | None = None,
    transcript: list[TranscriptSegment] | None = None,
    store: EventStore | None = None,
) -> AudioAnalysisResult:
    ts = base_timestamp or datetime.now(timezone.utc)
    th = thresholds or AudioThresholds()

    # Biomarcadores de perturbação idealmente na vogal sustentada; features
    # temporais/prosódicas na fala corrente.
    feats = extract_features(sustained_vowel if sustained_vowel is not None else waveform, sr)
    temporal = feats if sustained_vowel is None else extract_features(waveform, sr)

    # A transcrição é SEMPRE resolvida pelo chamador (webapp/orquestrador), que sabe
    # se a origem é mídia real (motor obrigatório) ou exemplo sintético (mock rotulado).
    # Aqui, ausência de transcrição significa "sem texto" — nunca texto inventado.
    transcript = list(transcript or [])

    # NLP clínico: fala do paciente (se diarizado) ou consulta inteira (sem diarização).
    ptext = patient_text(transcript) or " ".join(s.text for s in transcript)
    lang = AzureLanguageAdapter()
    entities = lang.extract_entities(ptext) if ptext else []
    critical = lang.critical_terms(ptext) if ptext else []
    sentiment = lang.sentiment(ptext) if ptext else "neutral"

    events: list[HealthEvent] = []

    def _emit(event_type: str, severity: Severity, metrics: dict, explanation: str) -> None:
        events.append(
            HealthEvent(
                patient_id=patient_id,
                modality=Modality.AUDIO,
                timestamp=ts,
                event_type=event_type,
                severity=severity,
                confidence=0.6,
                source="audio_biomarkers",
                metrics=metrics,
                explanation=explanation + _DISCLAIMER,
            )
        )

    if feats.reliable:
        if feats.jitter_local > th.jitter_max:
            _emit("jitter_elevado", Severity.MEDIUM,
                  {"jitter_pct": round(feats.jitter_local * 100, 2), "max_pct": th.jitter_max * 100},
                  f"Jitter {feats.jitter_local*100:.2f}% acima do limiar")
        if feats.hnr_db < th.hnr_min:
            _emit("hnr_baixo", Severity.MEDIUM,
                  {"hnr_db": round(feats.hnr_db, 1), "min_db": th.hnr_min},
                  f"HNR {feats.hnr_db:.1f} dB abaixo do limiar (voz mais ruidosa)")
        if feats.cpps < th.cpps_min:
            _emit("cpps_reduzido", Severity.LOW,
                  {"cpps": round(feats.cpps, 2), "min": th.cpps_min},
                  f"CPPS {feats.cpps:.2f} reduzido (possível disfonia)")

    if temporal.pause_ratio > th.pause_ratio_max:
        _emit("pausas_aumentadas", Severity.LOW,
              {"pause_ratio": round(temporal.pause_ratio, 2), "n_pauses": temporal.n_pauses},
              f"Pausas aumentadas ({temporal.pause_ratio*100:.0f}% do tempo) — possível fadiga/dispneia")

    if critical:
        _emit("termo_critico_fala", Severity.MEDIUM,
              {"terms": critical},
              f"Termos críticos na fala do paciente: {', '.join(critical)}")

    result = AudioAnalysisResult(
        patient_id=patient_id,
        features=feats,
        transcript=transcript,
        entities=entities,
        critical_terms=critical,
        sentiment=sentiment,
        events=events,
        nlp_provider=lang.provider_label(),
    )
    if store is not None:
        for e in events:
            store.append(e)
    return result
