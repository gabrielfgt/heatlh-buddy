"""Contrato canônico: HealthEvent e enums."""

from datetime import datetime

from health_buddy.schemas import (
    HealthEvent,
    Modality,
    RiskBand,
    Severity,
    utcnow,
)


def test_healthevent_roundtrip_json():
    e = HealthEvent(
        patient_id="p1", modality=Modality.VIDEO, timestamp=utcnow(),
        event_type="rom_reduzido", severity=Severity.MEDIUM, source="video_rules",
        metrics={"rom_min": 43},
    )
    dumped = e.model_dump_json()
    back = HealthEvent.model_validate_json(dumped)
    assert back.patient_id == "p1"
    assert back.modality == Modality.VIDEO
    assert back.metrics["rom_min"] == 43


def test_naive_timestamp_gets_utc():
    e = HealthEvent(
        patient_id="p", modality=Modality.VITAL, timestamp=datetime(2026, 1, 1, 12, 0),
        event_type="x", severity=Severity.LOW, source="s",
    )
    assert e.timestamp.tzinfo is not None


def test_severity_and_band_rank_order():
    assert Severity.CRITICAL.rank > Severity.HIGH.rank > Severity.LOW.rank
    assert RiskBand.RED.rank > RiskBand.AMBER.rank > RiskBand.GREEN.rank
