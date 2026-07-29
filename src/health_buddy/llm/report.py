"""Geração do relatório clínico em Markdown pt-BR.

O relatório cita timestamps e métricas VERBATIM dos eventos — o guardrail confere
que toda citação existe no input. Com chave, o GPT redige a prosa; sem chave, um
template determinístico produz um relatório íntegro e auditável.
"""

from __future__ import annotations

from collections import defaultdict

from health_buddy.llm.client import get_chat_model, llm_available
from health_buddy.observability.logging import get_logger
from health_buddy.rag.store import Doc
from health_buddy.schemas import HealthEvent, Modality, PatientRiskScore, TriageDecision

log = get_logger("llm.report")

_MODALITY_LABEL = {
    Modality.VITAL: "Sinais vitais",
    Modality.VIDEO: "Vídeo (movimento)",
    Modality.AUDIO: "Áudio (voz)",
    Modality.PRESCRIPTION: "Prescrições",
}
_DISCLAIMER = (
    "> ⚠️ **Apoio à decisão clínica — não é diagnóstico.** Gerado sobre dados "
    "sintéticos/desidentificados. Requer revisão de profissional habilitado."
)


def build_report(
    patient_id: str,
    risk: PatientRiskScore,
    events: list[HealthEvent],
    triage: TriageDecision,
    rag_docs: list[Doc],
) -> str:
    if llm_available():
        try:
            return _report_llm(patient_id, risk, events, triage, rag_docs)
        except Exception as exc:  # noqa: BLE001 - o relatório sai de um jeito ou de outro
            log.warning(
                "relatorio_llm_falhou_usando_fallback",
                patient_id=patient_id,
                error=f"{type(exc).__name__}: {exc}",
            )
    return _report_fallback(patient_id, risk, events, triage, rag_docs)


def _fmt_ts(e: HealthEvent) -> str:
    return e.timestamp.strftime("%d/%m %H:%M:%S")


def _report_fallback(
    patient_id: str,
    risk: PatientRiskScore,
    events: list[HealthEvent],
    triage: TriageDecision,
    rag_docs: list[Doc],
) -> str:
    band = risk.band.value if hasattr(risk.band, "value") else risk.band
    lines: list[str] = []
    lines.append(f"# Relatório de triagem — paciente {patient_id}")
    lines.append("")
    lines.append(_DISCLAIMER)
    lines.append("")
    lines.append(f"**Banda de risco:** `{band.upper()}`  |  **Escore de fusão:** {risk.score}  "
                 f"|  **Prioridade:** {triage.priority}")
    if risk.hard_override:
        lines.append(f"**Hard-override:** {risk.hard_override}")
    lines.append("")
    lines.append(f"**Resumo:** {triage.summary}")
    lines.append("")

    by_mod: dict[Modality, list[HealthEvent]] = defaultdict(list)
    for e in events:
        mod = e.modality if isinstance(e.modality, Modality) else Modality(e.modality)
        by_mod[mod].append(e)

    lines.append("## Evidências por modalidade")
    for mod in [Modality.VITAL, Modality.VIDEO, Modality.AUDIO, Modality.PRESCRIPTION]:
        evs = by_mod.get(mod)
        if not evs:
            continue
        lines.append(f"### {_MODALITY_LABEL[mod]}")
        for e in evs:
            sev = e.severity.value if hasattr(e.severity, "value") else e.severity
            lines.append(f"- `{_fmt_ts(e)}` **[{sev}]** {e.explanation}")
        lines.append("")

    lines.append("## Condutas sugeridas")
    for a in triage.recommended_actions:
        lines.append(f"- {a}")
    lines.append("")

    if triage.citations:
        lines.append("## Protocolos citados")
        used = {d.source: d for d in rag_docs}
        for c in triage.citations:
            doc = used.get(c)
            snippet = f" — {doc.text[:120]}…" if doc else ""
            lines.append(f"- **{c}**{snippet}")
        lines.append("")

    lines.append(f"_Revisão clínica obrigatória: {'sim' if triage.requires_clinician_review else 'não'}._")
    return "\n".join(lines)


def _report_llm(  # pragma: no cover - requer chave/rede
    patient_id: str,
    risk: PatientRiskScore,
    events: list[HealthEvent],
    triage: TriageDecision,
    rag_docs: list[Doc],
) -> str:
    model = get_chat_model()
    ev_lines = [f"- {_fmt_ts(e)} [{e.severity.value if hasattr(e.severity,'value') else e.severity}] "
                f"{e.explanation} | métricas={e.metrics}" for e in events]
    context = "\n".join(f"[{d.source}] {d.text}" for d in rag_docs)
    band_val = risk.band.value if hasattr(risk.band, "value") else risk.band
    system = (
        "Redija um relatório de triagem clínica em português (Markdown). Use APENAS os "
        "eventos e protocolos fornecidos. Cite timestamps e métricas VERBATIM do input; "
        "não invente números nem fontes. Comece com um aviso de que é apoio à decisão, "
        "não diagnóstico."
    )
    human = (
        f"Paciente {patient_id} | banda {band_val} | escore {risk.score}\n"
        f"Resumo da triagem: {triage.summary}\n"
        f"Eventos:\n" + "\n".join(ev_lines) + f"\n\nProtocolos:\n{context}\n"
        f"Condutas sugeridas: {triage.recommended_actions}"
    )
    return model.invoke([("system", system), ("human", human)]).content
