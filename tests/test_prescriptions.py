"""Prescrições: salto de dose e interação grave (hard-override)."""

from health_buddy.prescriptions.rules import analyze_prescriptions
from health_buddy.schemas import Severity
from health_buddy.synthetic.prescriptions import generate_prescription_history


def test_anomalous_history_flags_events():
    history = generate_prescription_history("p", anomalous=True)
    events = analyze_prescriptions(history, "p")
    types = {e.event_type for e in events}
    assert "salto_de_dose" in types
    assert "interacao_grave" in types


def test_grave_interaction_is_critical():
    history = generate_prescription_history("p", anomalous=True)
    events = analyze_prescriptions(history, "p")
    grave = [e for e in events if e.event_type == "interacao_grave"]
    assert grave and grave[0].severity == Severity.CRITICAL


def test_normal_history_is_quiet():
    history = generate_prescription_history("p", anomalous=False)
    events = analyze_prescriptions(history, "p")
    assert not any(e.event_type == "interacao_grave" for e in events)
