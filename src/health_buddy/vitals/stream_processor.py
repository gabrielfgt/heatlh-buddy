"""StreamProcessor — motor do núcleo de tempo real.

Consome amostras da fila, roda a cascata de detectores (NEWS2 → estatística
robusta → HalfSpaceTrees) por paciente, e aplica uma política de alerta com
PERSISTÊNCIA (anomalia sustentada por N amostras, não spike) e HISTERESE (só
limpa após M amostras calmas) — as duas defesas centrais contra alarm fatigue.

Escala apenas quando NEWS2 vermelho, OU ≥2 camadas concordam, OU há hard-override
de sinal crítico (SpO2). O GPT NÃO participa deste caminho: o disparo é
determinístico e explicável.

Mede a latência ingestão→decisão por amostra (a prova concreta do "tempo real").
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from health_buddy.schemas import (
    AlertPayload,
    HealthEvent,
    Modality,
    NEWS2Result,
    PatientRiskScore,
    RiskBand,
    Severity,
    VitalSample,
)
from health_buddy.store.event_store import EventStore
from health_buddy.vitals.ingestor import Ingestor
from health_buddy.vitals.news2 import NEWS2Engine
from health_buddy.vitals.robust_stats import BaselineReading, PatientBaselines
from health_buddy.vitals.streaming_ml import StreamingAnomalyModel
from health_buddy.vitals.window import SlidingWindow

_BAND_SEVERITY = {
    RiskBand.GREEN: Severity.LOW,
    RiskBand.AMBER: Severity.MEDIUM,
    RiskBand.RED: Severity.CRITICAL,
}


@dataclass
class ProcessResult:
    sample: VitalSample
    news2: NEWS2Result
    baseline: dict[str, BaselineReading]
    hst_score: float
    concurring_layers: int
    events: list[HealthEvent]
    alert: AlertPayload | None
    latency_ms: float


@dataclass
class _PatientState:
    window: SlidingWindow
    baselines: PatientBaselines
    hst: StreamingAnomalyModel
    consecutive_elevated: int = 0
    consecutive_calm: int = 0
    alert_active: bool = False
    active_band: RiskBand | None = None


class StreamProcessor:
    def __init__(
        self,
        store: EventStore | None = None,
        on_event: Callable[[HealthEvent], None] | None = None,
        on_alert: Callable[[AlertPayload], None] | None = None,
        on_result: Callable[[ProcessResult], None] | None = None,
        *,
        hst_threshold: float = 0.75,
        persistence: int = 3,
        hysteresis: int = 3,
        critical_spo2: float = 88.0,
        window_len: int = 120,
    ) -> None:
        self.store = store
        self.on_event = on_event
        self.on_alert = on_alert
        self.on_result = on_result
        self.hst_threshold = hst_threshold
        self.persistence = persistence
        self.hysteresis = hysteresis
        self.critical_spo2 = critical_spo2
        self.window_len = window_len
        self._engine = NEWS2Engine()
        self._patients: dict[str, _PatientState] = {}

    def _state(self, patient_id: str) -> _PatientState:
        st = self._patients.get(patient_id)
        if st is None:
            st = _PatientState(
                window=SlidingWindow(patient_id, maxlen=self.window_len),
                baselines=PatientBaselines(),
                hst=StreamingAnomalyModel(),
            )
            self._patients[patient_id] = st
        return st

    # ----------------------------------------------------------------- core
    def process(self, sample: VitalSample) -> ProcessResult:
        t0 = time.perf_counter()
        st = self._state(sample.patient_id)
        st.window.add(sample)

        news2 = self._engine.score(sample)
        readings = st.baselines.update(sample)
        hst_score = st.hst.learn_score(sample)

        events: list[HealthEvent] = []

        # (1) NEWS2 elevado
        if news2.band != RiskBand.GREEN:
            events.append(
                HealthEvent(
                    patient_id=sample.patient_id,
                    modality=Modality.VITAL,
                    timestamp=sample.timestamp,
                    event_type=f"news2_{news2.band.value}",
                    severity=_BAND_SEVERITY[news2.band],
                    confidence=0.9,
                    source="news2",
                    metrics={
                        "total": news2.total,
                        "partial": news2.partial,
                        "per_parameter": news2.per_parameter,
                        "missing": news2.missing,
                    },
                    explanation=news2.response,
                )
            )

        # (2) Desvio do baseline individual
        robust_hits = [r for r in readings.values() if r.is_anomaly]
        for r in robust_hits:
            events.append(
                HealthEvent(
                    patient_id=sample.patient_id,
                    modality=Modality.VITAL,
                    timestamp=sample.timestamp,
                    event_type="baseline_deviation",
                    severity=Severity.MEDIUM,
                    confidence=min(1.0, abs(r.robust_z) / 6.0),
                    source="robust_stats",
                    metrics={
                        "signal": r.signal,
                        "value": round(r.value, 2),
                        "median": round(r.median, 2),
                        "robust_z": round(r.robust_z, 2),
                    },
                    explanation=(
                        f"{r.signal} = {r.value:.1f} desviou do baseline individual "
                        f"(mediana {r.median:.1f}, z robusto {r.robust_z:.1f})"
                    ),
                )
            )

        # (3) ML de streaming
        if hst_score >= self.hst_threshold:
            events.append(
                HealthEvent(
                    patient_id=sample.patient_id,
                    modality=Modality.VITAL,
                    timestamp=sample.timestamp,
                    event_type="ml_streaming_anomaly",
                    severity=Severity.LOW,
                    confidence=hst_score,
                    source="halfspacetrees",
                    metrics={"score": round(hst_score, 3)},
                    explanation=f"Score de anomalia em streaming = {hst_score:.2f}",
                )
            )

        # Concordância entre camadas
        concurring = sum(
            [news2.band != RiskBand.GREEN, len(robust_hits) > 0, hst_score >= self.hst_threshold]
        )
        hard_override = (
            "spo2_critico"
            if (sample.spo2 is not None and sample.spo2 <= self.critical_spo2)
            else None
        )
        elevated = news2.band == RiskBand.RED or concurring >= 2 or hard_override is not None

        # Banda efetiva do momento (para o alerta e para escalonamento)
        if news2.band == RiskBand.RED or hard_override is not None:
            effective_band = RiskBand.RED
        elif elevated:
            effective_band = RiskBand.AMBER
        else:
            effective_band = RiskBand.GREEN

        # Persistência + histerese
        if elevated:
            st.consecutive_elevated += 1
            st.consecutive_calm = 0
        else:
            st.consecutive_calm += 1
            st.consecutive_elevated = 0

        alert: AlertPayload | None = None
        rising_edge = st.consecutive_elevated >= self.persistence and not st.alert_active
        escalation = (
            st.alert_active
            and st.active_band is not None
            and effective_band.rank > st.active_band.rank
        )
        if rising_edge or escalation:
            st.alert_active = True
            st.active_band = effective_band
            alert = self._build_alert(sample, news2, hst_score, events, hard_override, effective_band)
            if escalation:
                alert.status = "escalated"
        elif st.alert_active and st.consecutive_calm >= self.hysteresis:
            st.alert_active = False  # resolvido
            st.active_band = None

        # Persistência no store
        if self.store is not None:
            for e in events:
                self.store.append(e)

        latency_ms = (time.perf_counter() - t0) * 1000.0
        if alert is not None:
            alert.latency_ms = latency_ms

        result = ProcessResult(
            sample=sample,
            news2=news2,
            baseline=readings,
            hst_score=hst_score,
            concurring_layers=concurring,
            events=events,
            alert=alert,
            latency_ms=latency_ms,
        )

        # Callbacks
        if self.on_event:
            for e in events:
                self.on_event(e)
        if alert is not None and self.on_alert:
            self.on_alert(alert)
        if self.on_result:
            self.on_result(result)
        return result

    def _build_alert(
        self,
        sample: VitalSample,
        news2: NEWS2Result,
        hst_score: float,
        events: list[HealthEvent],
        hard_override: str | None,
        band: RiskBand,
    ) -> AlertPayload:
        risk = PatientRiskScore(
            patient_id=sample.patient_id,
            timestamp=sample.timestamp,
            score=float(news2.total),
            band=band,
            contributions={"news2": float(news2.total), "hst": round(hst_score, 3)},
            triggering_events=events,
            hard_override=hard_override,
            explanation=news2.response,
        )
        return AlertPayload(
            patient_id=sample.patient_id,
            band=band,
            risk_score=risk,
            requires_clinician_review=True,
            status="open",
        )

    # ------------------------------------------------------------------ run
    def run(self, ingestor: Ingestor) -> list[ProcessResult]:
        """Consome a fila até o fim, retornando todos os resultados."""
        results: list[ProcessResult] = []
        for sample in ingestor:
            results.append(self.process(sample))
        return results
