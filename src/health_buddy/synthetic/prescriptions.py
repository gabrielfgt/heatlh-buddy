"""Histórico de prescrições sintético com anomalias controladas."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from health_buddy.prescriptions.rules import Prescription

_BASE = datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc)


def generate_prescription_history(patient_id: str, anomalous: bool = True) -> list[Prescription]:
    d0 = _BASE
    history = [
        Prescription(patient_id, "losartana", 50, "VO", "1x/dia", d0),
        Prescription(patient_id, "dipirona", 500, "VO", "6/6h", d0 + timedelta(hours=2)),
        Prescription(patient_id, "furosemida", 40, "VO", "1x/dia", d0 + timedelta(days=1)),
    ]
    if anomalous:
        history += [
            # salto abrupto de dose de furosemida (+200%)
            Prescription(patient_id, "furosemida", 120, "VO", "1x/dia", d0 + timedelta(days=2)),
            # introduz varfarina → interação grave com dipirona (sangramento)
            Prescription(patient_id, "varfarina", 5, "VO", "1x/dia", d0 + timedelta(days=2, hours=1)),
        ]
    return history
