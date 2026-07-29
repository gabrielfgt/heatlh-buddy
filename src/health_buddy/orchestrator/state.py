"""Estado compartilhado do grafo de orquestração.

`events` usa o reducer `operator.add`: os analisadores rodam em paralelo (fan-out)
e suas listas de HealthEvent são concatenadas no fan-in (signal_store).
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class CaseState(TypedDict, total=False):
    bundle: dict[str, Any]
    patient_id: str
    reference_time: Any     # datetime — alinha observações batch à janela dos vitais
    events: Annotated[list, operator.add]
    vitals_result: dict[str, Any]
    video_result: dict[str, Any]
    audio_result: Any
    prescription_result: dict[str, Any]
    risk: Any               # PatientRiskScore
    rag_docs: list          # list[Doc]
    band: str
    triage: Any             # TriageDecision
    report: str
    alert: Any              # AlertPayload
    deliveries: list        # list[dict] — prova de entrega por destino (ver alerting/dispatch)
    guardrail_ok: bool
    guardrail_issues: list[str]
    human_decision: str | None
    finalized: bool
