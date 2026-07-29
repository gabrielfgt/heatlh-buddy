"""Construção e execução do grafo LangGraph.

Fluxo: ingest → (fan-out: vitals | video | audio | prescription) → signal_store
(fan-in) → fusion → triage(GPT) → guardrails → route_by_risk →
{alerting → human_review} | log_audit → END.

Human-in-the-loop: em banda amarela/vermelha, `human_review` deixa o alerta
`open` até receber uma decisão (`human_decision`), emulando o interrupt do
LangGraph. Em produção, usa-se `interrupt()` + SqliteSaver como checkpointer
durável; aqui a auditoria fica na AuditTrail (SQLite) para manter o core robusto.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from langgraph.graph import END, START, StateGraph

from health_buddy.alerting.dispatch import AlertDispatcher
from health_buddy.alerting.sinks import NotificationSink
from health_buddy.orchestrator import nodes as N
from health_buddy.orchestrator.state import CaseState
from health_buddy.rag.store import KnowledgeBase
from health_buddy.store.audit import AuditTrail
from health_buddy.store.event_store import EventStore

_ANALYZERS = ["vitals_analyzer", "video_analyzer", "audio_analyzer", "prescription_analyzer"]


@dataclass
class OrchestratorContext:
    store: EventStore | None = None
    audit: AuditTrail | None = None
    kb: KnowledgeBase = field(default_factory=lambda: KnowledgeBase().load_default())
    sinks: list[NotificationSink] = field(default_factory=list)
    #: Entregador com retentativa e registro. Se ausente, é montado a partir de
    #: `sinks` — assim quem já passava `sinks=[...]` continua funcionando.
    dispatcher: AlertDispatcher | None = None


def build_graph(ctx: OrchestratorContext):
    g = StateGraph(CaseState)
    g.add_node("ingest", N.make_ingest(ctx))
    g.add_node("vitals_analyzer", N.make_vitals_analyzer(ctx))
    g.add_node("video_analyzer", N.make_video_analyzer(ctx))
    g.add_node("audio_analyzer", N.make_audio_analyzer(ctx))
    g.add_node("prescription_analyzer", N.make_prescription_analyzer(ctx))
    g.add_node("signal_store", N.make_signal_store(ctx))
    g.add_node("fusion", N.make_fusion(ctx))
    g.add_node("triage", N.make_triage(ctx))
    g.add_node("guardrails", N.make_guardrails(ctx))
    g.add_node("alerting", N.make_alerting(ctx))
    g.add_node("human_review", N.make_human_review(ctx))
    g.add_node("log_audit", N.make_log_audit(ctx))

    g.add_edge(START, "ingest")
    for a in _ANALYZERS:
        g.add_edge("ingest", a)
        g.add_edge(a, "signal_store")
    g.add_edge("signal_store", "fusion")
    g.add_edge("fusion", "triage")
    g.add_edge("triage", "guardrails")
    g.add_conditional_edges(
        "guardrails", N.route_by_risk, {"alert": "alerting", "log": "log_audit"}
    )
    g.add_edge("alerting", "human_review")
    g.add_edge("human_review", END)
    g.add_edge("log_audit", END)
    return g.compile()


class HealthBuddyOrchestrator:
    def __init__(self, ctx: OrchestratorContext | None = None) -> None:
        self.ctx = ctx or OrchestratorContext()
        self.app = build_graph(self.ctx)

    def run(self, bundle: dict[str, Any], human_decision: str | None = None) -> dict[str, Any]:
        init: CaseState = {"bundle": bundle, "events": [], "human_decision": human_decision}
        return self.app.invoke(init)

    def mermaid(self) -> str:  # pragma: no cover
        return self.app.get_graph().draw_mermaid()
