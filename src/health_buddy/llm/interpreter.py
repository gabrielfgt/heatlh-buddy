"""Triagem estruturada: eventos + escore + protocolos → TriageDecision.

O GPT recebe SOMENTE eventos já estruturados (nunca a mídia crua) e produz uma
decisão de triagem aterrada nos protocolos recuperados. Sem chave, um caminho
DETERMINÍSTICO produz a mesma estrutura — o sistema nunca depende do LLM para
funcionar. O GPT explica e prioriza; nunca calcula o score nem dispara o alerta.
"""

from __future__ import annotations

from health_buddy.llm.client import get_chat_model, llm_available
from health_buddy.observability.logging import get_logger
from health_buddy.rag.store import Doc
from health_buddy.schemas import HealthEvent, PatientRiskScore, RiskBand, TriageDecision

log = get_logger("llm.interpreter")

_ACTIONS = {
    RiskBand.RED: [
        "Acionar o time de resposta rápida imediatamente",
        "Reavaliar o paciente à beira do leito",
        "Reforçar monitorização contínua de sinais vitais",
    ],
    RiskBand.AMBER: [
        "Solicitar revisão médica urgente",
        "Aumentar a frequência de aferição dos sinais vitais",
        "Reavaliar em até 1 hora",
    ],
    RiskBand.GREEN: ["Manter monitoramento de rotina"],
}
_PRIORITY = {RiskBand.RED: 1, RiskBand.AMBER: 3, RiskBand.GREEN: 5}

_SYSTEM = (
    "Você é um assistente de triagem clínica. NÃO é diagnóstico. Você recebe eventos "
    "JÁ estruturados e um escore de risco JÁ calculado — nunca recalcule números. "
    "Priorize, explique e recomende condutas de forma concisa, em português. "
    "Cite APENAS as fontes de protocolo fornecidas (campo source). Toda saída é "
    "sugestão para revisão médica obrigatória."
)


def _band(risk: PatientRiskScore) -> RiskBand:
    return risk.band if isinstance(risk.band, RiskBand) else RiskBand(risk.band)


def triage(
    patient_id: str,
    risk: PatientRiskScore,
    events: list[HealthEvent],
    rag_docs: list[Doc],
) -> TriageDecision:
    band = _band(risk)
    if llm_available():
        try:
            return _triage_llm(patient_id, risk, events, rag_docs, band)
        except Exception as exc:  # noqa: BLE001 - a triagem NUNCA pode depender do LLM
            # A banda e o disparo já são determinísticos; aqui só se perde a
            # redação. Mas a falha tem de aparecer no log.
            log.warning(
                "triagem_llm_falhou_usando_fallback",
                patient_id=patient_id,
                error=f"{type(exc).__name__}: {exc}",
            )
    return _triage_fallback(patient_id, risk, events, rag_docs, band)


def _triage_fallback(
    patient_id: str,
    risk: PatientRiskScore,
    events: list[HealthEvent],
    rag_docs: list[Doc],
    band: RiskBand,
) -> TriageDecision:
    top = sorted(events, key=lambda e: e.severity.rank, reverse=True)[:4]
    findings = "; ".join(e.explanation for e in top) if top else "sem achados relevantes"
    summary = (
        f"Paciente {patient_id} em banda {band.value.upper()} (escore {risk.score}). "
        f"Principais achados: {findings}. {risk.explanation}"
    )
    citations = list(dict.fromkeys(d.source for d in rag_docs))
    return TriageDecision(
        patient_id=patient_id,
        band=band,
        priority=_PRIORITY[band],
        summary=summary,
        recommended_actions=list(_ACTIONS[band]),
        citations=citations,
        requires_clinician_review=band != RiskBand.GREEN,
    )


def _triage_llm(  # pragma: no cover - requer chave/rede
    patient_id: str,
    risk: PatientRiskScore,
    events: list[HealthEvent],
    rag_docs: list[Doc],
    band: RiskBand,
) -> TriageDecision:
    model = get_chat_model().with_structured_output(TriageDecision)
    events_json = [
        {
            "modality": e.modality.value if hasattr(e.modality, "value") else e.modality,
            "event_type": e.event_type,
            "timestamp": e.timestamp.isoformat(),
            "severity": e.severity.value if hasattr(e.severity, "value") else e.severity,
            "explanation": e.explanation,
            "metrics": e.metrics,
        }
        for e in events
    ]
    context = "\n".join(f"[{d.source}] {d.text}" for d in rag_docs)
    prompt = (
        f"Paciente: {patient_id}\nBanda de risco (JÁ calculada): {band.value}\n"
        f"Escore: {risk.score}\nEventos:\n{events_json}\n\n"
        f"Protocolos disponíveis (cite só estes 'source'):\n{context}"
    )
    result: TriageDecision = model.invoke([("system", _SYSTEM), ("human", prompt)])
    # Blindagem: papel/banda vêm do sistema determinístico, não do LLM.
    result.patient_id = patient_id
    result.band = band
    result.requires_clinician_review = band != RiskBand.GREEN or result.requires_clinician_review
    return result
