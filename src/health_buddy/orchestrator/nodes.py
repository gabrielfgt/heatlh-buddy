"""Nós do grafo de orquestração (fábricas ligadas a um contexto de dependências).

Cada fábrica recebe o `OrchestratorContext` (store, audit, base de conhecimento) e
retorna a função-nó que o LangGraph executa. Mantém as dependências fora do estado.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Callable

from health_buddy.alerting.dispatch import AlertDispatcher
from health_buddy.audio.pipeline import analyze_audio
from health_buddy.fusion.scoring import LateFusion
from health_buddy.llm.interpreter import triage as run_triage
from health_buddy.llm.report import build_report
from health_buddy.prescriptions.rules import analyze_prescriptions
from health_buddy.schemas import AlertPayload, HealthEvent, RiskBand
from health_buddy.video.pipeline import analyze_landmarks
from health_buddy.vitals.stream_processor import StreamProcessor

if TYPE_CHECKING:
    from health_buddy.orchestrator.graph import OrchestratorContext


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def reduce_vital_events(events: list[HealthEvent]) -> list[HealthEvent]:
    """Condensa os (muitos) eventos de vitais nos representativos, para não
    dominar a fusão: o pior NEWS2, um baseline_deviation por sinal e o pior ML."""
    worst_news2: HealthEvent | None = None
    per_signal: dict[str, HealthEvent] = {}
    worst_ml: HealthEvent | None = None
    for e in events:
        if e.event_type.startswith("news2_"):
            if worst_news2 is None or e.metrics.get("total", 0) > worst_news2.metrics.get("total", 0):
                worst_news2 = e
        elif e.event_type == "baseline_deviation":
            sig = e.metrics.get("signal", "?")
            if sig not in per_signal or abs(e.metrics.get("robust_z", 0)) > abs(
                per_signal[sig].metrics.get("robust_z", 0)
            ):
                per_signal[sig] = e
        elif e.event_type == "ml_streaming_anomaly":
            if worst_ml is None or e.confidence > worst_ml.confidence:
                worst_ml = e
    out: list[HealthEvent] = []
    if worst_news2:
        out.append(worst_news2)
    out.extend(per_signal.values())
    if worst_ml:
        out.append(worst_ml)
    return out


def _build_query(events: list[HealthEvent]) -> str:
    return " ".join(dict.fromkeys(e.event_type.replace("_", " ") + " " + e.explanation for e in events))


# --------------------------------------------------------------------------- #
# Nós
# --------------------------------------------------------------------------- #
def make_ingest(ctx: "OrchestratorContext") -> Callable:
    def node(state):
        bundle = state["bundle"]
        # Alinha as observações batch (vídeo/áudio) à janela dos vitais.
        vitals = bundle.get("vitals") or []
        ref = vitals[-1].timestamp if vitals else datetime.now(timezone.utc)
        return {"patient_id": bundle["patient_id"], "reference_time": ref}

    return node


def make_vitals_analyzer(ctx: "OrchestratorContext") -> Callable:
    def node(state):
        bundle = state["bundle"]
        samples = bundle.get("vitals") or []
        alerts = []
        sp = StreamProcessor(on_alert=lambda a: alerts.append(a))
        peak = 0
        for s in samples:
            r = sp.process(s)
            peak = max(peak, r.news2.total)
        # A fusão recebe apenas os eventos CONFIRMADOS por persistência (os que
        # geraram alerta), não desvios transitórios por amostra — evita que ruído
        # do baseline infle o escore de fusão.
        if alerts:
            worst = max(alerts, key=lambda a: (a.band.rank, a.risk_score.score))
            events = reduce_vital_events(worst.risk_score.triggering_events)
        else:
            events = []
        return {
            "events": events,
            "vitals_result": {"peak_news2": peak, "n_samples": len(samples), "n_alerts": len(alerts)},
        }

    return node


def make_video_analyzer(ctx: "OrchestratorContext") -> Callable:
    def node(state):
        bundle = state["bundle"]
        lm = bundle.get("video_landmarks")
        if lm is None:
            return {"video_result": {"skipped": True}}
        res = analyze_landmarks(
            lm, exercise=bundle.get("video_exercise", "squat"), patient_id=state["patient_id"],
            base_timestamp=state.get("reference_time"),
        )
        return {"events": res.events, "video_result": res.metrics}

    return node


def make_audio_analyzer(ctx: "OrchestratorContext") -> Callable:
    def node(state):
        bundle = state["bundle"]
        audio = bundle.get("audio")
        if not audio:
            return {"audio_result": None}
        res = analyze_audio(
            audio["waveform"], sr=audio.get("sr", 16000), patient_id=state["patient_id"],
            sustained_vowel=audio.get("sustained_vowel"),
            transcript=audio.get("transcript"), base_timestamp=state.get("reference_time"),
        )
        return {"events": res.events, "audio_result": res}

    return node


def make_prescription_analyzer(ctx: "OrchestratorContext") -> Callable:
    def node(state):
        bundle = state["bundle"]
        rx = bundle.get("prescriptions")
        if not rx:
            return {"prescription_result": {"skipped": True}}
        events = analyze_prescriptions(rx, patient_id=state["patient_id"])
        return {"events": events, "prescription_result": {"n_events": len(events)}}

    return node


def make_signal_store(ctx: "OrchestratorContext") -> Callable:
    def node(state):
        events = state.get("events", [])
        if ctx.store is not None:
            for e in events:
                ctx.store.append(e)
        if ctx.audit is not None:
            ctx.audit.record(
                actor="signal_store", action="events_persisted",
                patient_id=state["patient_id"], payload={"n_events": len(events)},
            )
        return {}

    return node


def make_fusion(ctx: "OrchestratorContext") -> Callable:
    fusion = LateFusion.from_config()

    def node(state):
        events = state.get("events", [])
        risk = fusion.score(state["patient_id"], events)
        docs = ctx.kb.search(_build_query(events), k=3) if events else []
        band = risk.band if isinstance(risk.band, str) else risk.band.value
        return {"risk": risk, "rag_docs": docs, "band": band}

    return node


def make_triage(ctx: "OrchestratorContext") -> Callable:
    def node(state):
        risk = state["risk"]
        decision = run_triage(state["patient_id"], risk, state.get("events", []), state.get("rag_docs", []))
        return {"triage": decision}

    return node


def make_guardrails(ctx: "OrchestratorContext") -> Callable:
    def node(state):
        triage = state["triage"]
        docs = state.get("rag_docs", [])
        valid_sources = {d.source for d in docs}
        issues: list[str] = []
        kept = [c for c in triage.citations if c in valid_sources]
        for c in triage.citations:
            if c not in valid_sources:
                issues.append(f"citação inexistente removida: {c}")
        triage.citations = kept
        return {"triage": triage, "guardrail_ok": not issues, "guardrail_issues": issues}

    return node


def make_alerting(ctx: "OrchestratorContext") -> Callable:
    # Montado uma vez por grafo: `sinks=[...]` continua sendo a forma antiga de
    # configurar, `dispatcher=` a forma nova (com retentativa e registro).
    dispatcher = ctx.dispatcher or AlertDispatcher(sinks=list(ctx.sinks))

    def node(state):
        risk = state["risk"]
        triage = state["triage"]
        report = build_report(state["patient_id"], risk, state.get("events", []), triage, state.get("rag_docs", []))
        band = risk.band if isinstance(risk.band, RiskBand) else RiskBand(risk.band)
        alert = AlertPayload(
            patient_id=state["patient_id"], band=band, risk_score=risk, triage=triage,
            requires_clinician_review=True, status="open",
        )
        # Entrega nunca levanta: perder a análise clínica porque um webhook caiu
        # trocaria um problema por um pior. A falha volta como dado, não exceção.
        deliveries = [d.as_dict() for d in dispatcher.dispatch(alert)]
        if ctx.audit is not None:
            ctx.audit.record(
                actor="alerting", action="alert_raised", patient_id=state["patient_id"],
                payload={
                    "band": band.value,
                    "score": risk.score,
                    # A distinção que importa numa auditoria: houve alerta × alguém foi avisado.
                    "notified": any(d["status"] == "delivered" for d in deliveries),
                    "deliveries": deliveries,
                },
            )
        return {"alert": alert, "report": report, "deliveries": deliveries}

    return node


def make_human_review(ctx: "OrchestratorContext") -> Callable:
    def node(state):
        alert = state["alert"]
        decision = state.get("human_decision")
        if decision in {"approve", "acknowledge"}:
            alert.status = "acknowledged"
            finalized = True
            action = "human_approved"
        elif decision == "dismiss":
            alert.status = "resolved"
            finalized = True
            action = "human_dismissed"
        else:
            alert.status = "open"  # aguardando revisão (interrupt em produção)
            finalized = False
            action = "awaiting_review"
        if ctx.audit is not None:
            ctx.audit.record(
                actor="human_review", action=action, patient_id=state["patient_id"],
                payload={"decision": decision, "status": alert.status},
            )
        return {"alert": alert, "finalized": finalized}

    return node


def make_log_audit(ctx: "OrchestratorContext") -> Callable:
    def node(state):
        if ctx.audit is not None:
            ctx.audit.record(
                actor="router", action="routine_no_alert", patient_id=state["patient_id"],
                payload={"band": state.get("band")},
            )
        return {"finalized": True}

    return node


def route_by_risk(state) -> str:
    band = state.get("band", "green")
    return "alert" if band in {"amber", "red"} else "log"
