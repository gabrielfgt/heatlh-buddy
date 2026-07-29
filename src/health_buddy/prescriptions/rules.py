"""Regras determinísticas de anomalia em prescrições.

Cobre: (1) salto abrupto de dose vs. dose anterior do mesmo fármaco; (2)
duplicidade terapêutica; (3) dose acima do teto diário; (4) interações
medicamentosas conhecidas. Interação grave é hard-override (força banda vermelha
na fusão).

O léxico é ilustrativo (MVP). Em produção, integrar base ANVISA/bulário e uma
fonte de interações validada; o GPT (ver nlp.py) complementa, nunca decide.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from health_buddy.schemas import HealthEvent, Modality, Severity

# Teto diário (mg) — ilustrativo
_CEILINGS = {
    "dipirona": 4000,
    "amoxicilina": 3000,
    "metformina": 2550,
    "losartana": 100,
    "captopril": 150,
    "furosemida": 600,
    "tramadol": 400,
    "morfina": 200,
}

# Interações conhecidas (par → (gravidade, motivo))
_INTERACTIONS = {
    frozenset({"varfarina", "dipirona"}): ("grave", "aumento do risco de sangramento"),
    frozenset({"tramadol", "morfina"}): ("grave", "depressão respiratória / sedação aditiva"),
    frozenset({"losartana", "furosemida"}): ("moderada", "risco de hipotensão/desidratação"),
    frozenset({"captopril", "losartana"}): ("moderada", "duplo bloqueio do SRAA — hipercalemia"),
}

# Classe terapêutica (para duplicidade)
_CLASS = {
    "losartana": "anti-hipertensivo",
    "captopril": "anti-hipertensivo",
    "tramadol": "opioide",
    "morfina": "opioide",
}


def known_drugs() -> set[str]:
    """Fármacos que alguma regra deste módulo sabe avaliar.

    Serve ao extrator de texto (`prescriptions/nlp.py`): um fármaco com teto
    definido aqui mas ausente do léxico de NLP ficaria invisível exatamente para
    a regra que existe para ele.
    """
    drugs = set(_CEILINGS) | set(_CLASS)
    for pair in _INTERACTIONS:
        drugs |= set(pair)
    return drugs


@dataclass
class Prescription:
    patient_id: str
    drug: str
    dose_mg: float
    route: str = "VO"
    frequency: str = "1x/dia"
    timestamp: datetime | None = None
    raw_text: str = ""

    def daily_mg(self) -> float:
        mult = {"1x/dia": 1, "2x/dia": 2, "3x/dia": 3, "4x/dia": 4, "6/6h": 4, "8/8h": 3, "12/12h": 2}
        return self.dose_mg * mult.get(self.frequency, 1)


def analyze_prescriptions(
    history: list[Prescription],
    patient_id: str,
    dose_jump_ratio: float = 0.5,
    store=None,
) -> list[HealthEvent]:
    """`history` = prescrições ordenadas no tempo (mais antigas → mais novas)."""
    events: list[HealthEvent] = []
    now = datetime.now(timezone.utc)
    last_dose: dict[str, float] = {}
    active: dict[str, Prescription] = {}

    for rx in history:
        ts = rx.timestamp or now
        drug = rx.drug.lower()

        # (1) salto de dose
        if drug in last_dose and last_dose[drug] > 0:
            delta = (rx.dose_mg - last_dose[drug]) / last_dose[drug]
            if abs(delta) >= dose_jump_ratio:
                events.append(
                    HealthEvent(
                        patient_id=patient_id, modality=Modality.PRESCRIPTION, timestamp=ts,
                        event_type="salto_de_dose", severity=Severity.MEDIUM, confidence=0.8,
                        source="prescription_rules",
                        metrics={"drug": drug, "from_mg": last_dose[drug], "to_mg": rx.dose_mg,
                                 "delta_pct": round(delta * 100, 0)},
                        explanation=f"Dose de {drug} mudou {delta*100:+.0f}% "
                                    f"({last_dose[drug]:.0f}→{rx.dose_mg:.0f} mg)",
                    )
                )
        last_dose[drug] = rx.dose_mg

        # (3) teto de dose
        ceiling = _CEILINGS.get(drug)
        if ceiling and rx.daily_mg() > ceiling:
            events.append(
                HealthEvent(
                    patient_id=patient_id, modality=Modality.PRESCRIPTION, timestamp=ts,
                    event_type="dose_acima_do_teto", severity=Severity.HIGH, confidence=0.85,
                    source="prescription_rules",
                    metrics={"drug": drug, "daily_mg": rx.daily_mg(), "ceiling_mg": ceiling},
                    explanation=f"{drug}: {rx.daily_mg():.0f} mg/dia acima do teto ({ceiling} mg/dia)",
                )
            )
        active[drug] = rx

    # (2) duplicidade terapêutica
    classes: dict[str, list[str]] = {}
    for drug in active:
        cls = _CLASS.get(drug)
        if cls:
            classes.setdefault(cls, []).append(drug)
    for cls, drugs in classes.items():
        if len(drugs) > 1:
            events.append(
                HealthEvent(
                    patient_id=patient_id, modality=Modality.PRESCRIPTION, timestamp=now,
                    event_type="duplicidade_terapeutica", severity=Severity.MEDIUM, confidence=0.75,
                    source="prescription_rules",
                    metrics={"class": cls, "drugs": drugs},
                    explanation=f"Duplicidade na classe '{cls}': {', '.join(drugs)}",
                )
            )

    # (4) interações
    drugs_set = set(active)
    for pair, (grav, motivo) in _INTERACTIONS.items():
        if pair <= drugs_set:
            sev = Severity.CRITICAL if grav == "grave" else Severity.MEDIUM
            etype = "interacao_grave" if grav == "grave" else "interacao_moderada"
            events.append(
                HealthEvent(
                    patient_id=patient_id, modality=Modality.PRESCRIPTION, timestamp=now,
                    event_type=etype, severity=sev, confidence=0.8,
                    source="prescription_rules",
                    metrics={"drugs": sorted(pair), "gravidade": grav},
                    explanation=f"Interação {grav} ({' + '.join(sorted(pair))}): {motivo} "
                                f"— sugestão para revisão médica obrigatória",
                )
            )

    if store is not None:
        for e in events:
            store.append(e)
    return events
