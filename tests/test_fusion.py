"""Fusão multimodal: hard-override e agregação de contribuições."""

from datetime import datetime, timezone

from health_buddy.fusion.scoring import LateFusion
from health_buddy.schemas import HealthEvent, Modality, RiskBand, Severity

TS = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _ev(modality, event_type, severity, conf=1.0):
    return HealthEvent(
        patient_id="p", modality=modality, timestamp=TS, event_type=event_type,
        severity=severity, confidence=conf, source="test",
    )


def test_critical_event_forces_red():
    fusion = LateFusion()
    events = [_ev(Modality.PRESCRIPTION, "interacao_grave", Severity.CRITICAL)]
    risk = fusion.score("p", events)
    assert risk.band == RiskBand.RED
    assert risk.hard_override == "interacao_grave"


def test_no_events_is_green():
    risk = LateFusion().score("p", [])
    assert risk.band == RiskBand.GREEN
    assert risk.score == 0


def test_contributions_split_by_modality():
    fusion = LateFusion()
    events = [
        _ev(Modality.VITAL, "news2_amber", Severity.MEDIUM),
        _ev(Modality.AUDIO, "jitter_elevado", Severity.MEDIUM),
    ]
    risk = fusion.score("p", events)
    assert "vital" in risk.contributions and "audio" in risk.contributions
    # vitais têm peso maior que áudio
    assert risk.contributions["vital"] > risk.contributions["audio"]
