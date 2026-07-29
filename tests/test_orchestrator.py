"""Integração: grafo LangGraph de ponta a ponta sobre o caso multimodal."""

import pytest

from health_buddy.alerting.sinks import CollectingSink
from health_buddy.orchestrator.graph import HealthBuddyOrchestrator, OrchestratorContext
from health_buddy.schemas import HealthEvent, RiskBand
from health_buddy.store.audit import AuditTrail
from health_buddy.store.event_store import EventStore
from health_buddy.synthetic.case import build_case_bundle


@pytest.fixture
def orchestrator():
    ctx = OrchestratorContext(store=EventStore(":memory:"), audit=AuditTrail(":memory:"), sinks=[CollectingSink()])
    return HealthBuddyOrchestrator(ctx), ctx


def test_deteriorating_case_is_red_and_grounded(orchestrator):
    orch, ctx = orchestrator
    bundle = build_case_bundle("UTI-001", deteriorating=True)
    final = orch.run(bundle, human_decision=None)

    assert final["band"] == "red"
    assert final["risk"].hard_override is not None
    # contribuições vindas de múltiplas modalidades (fusão multimodal)
    assert len(final["risk"].contributions) >= 3
    # guardrail: toda citação existe no contexto recuperado
    valid = {d.source for d in final["rag_docs"]}
    assert set(final["triage"].citations) <= valid
    assert final["guardrail_ok"]
    # eventos são HealthEvent válidos
    assert all(isinstance(e, HealthEvent) for e in final["events"])
    assert "# Relatório de triagem" in final["report"]


def test_human_in_the_loop(orchestrator):
    orch, ctx = orchestrator
    bundle = build_case_bundle("UTI-001", deteriorating=True)

    pending = orch.run(bundle, human_decision=None)
    assert pending["alert"].status == "open"
    assert not pending["finalized"]

    approved = orch.run(bundle, human_decision="approve")
    assert approved["alert"].status == "acknowledged"
    assert approved["finalized"]
    # a trilha de auditoria registrou a decisão humana
    actions = {r["action"] for r in ctx.audit.history("UTI-001")}
    assert "human_approved" in actions
    assert "alert_raised" in actions


def test_stable_case_no_alert(orchestrator):
    orch, ctx = orchestrator
    bundle = build_case_bundle("UTI-999", deteriorating=False)
    final = orch.run(bundle)
    assert final["band"] in {"green", "amber"}
    if final["band"] == "green":
        assert final.get("alert") is None
