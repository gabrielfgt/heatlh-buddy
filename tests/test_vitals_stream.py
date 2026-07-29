"""Núcleo de tempo real: alerta dispara no paciente que deteriora, não no estável."""

from health_buddy.synthetic import generate_cohort
from health_buddy.vitals.ingestor import InMemoryQueueIngestor
from health_buddy.vitals.replayer import Replayer
from health_buddy.vitals.stream_processor import StreamProcessor


def _run():
    cohort = generate_cohort(n=120, interval_min=1.0)
    allsamples = sorted(
        [s for lst in cohort.values() for s in lst], key=lambda s: (s.timestamp, s.patient_id)
    )
    alerts = []
    sp = StreamProcessor(on_alert=lambda a: alerts.append(a))
    ing = InMemoryQueueIngestor()
    Replayer(realtime=False).replay(allsamples, ing)
    results = sp.run(ing)
    return results, alerts


def test_deteriorating_patient_alerts():
    results, alerts = _run()
    patients_alerted = {a.patient_id for a in alerts}
    assert "UTI-001" in patients_alerted
    assert "UTI-002" not in patients_alerted  # estável
    assert "UTI-003" not in patients_alerted


def test_escalation_to_red():
    _, alerts = _run()
    bands = [a.band.value for a in alerts if a.patient_id == "UTI-001"]
    assert "red" in bands  # chega a vermelho


def test_latency_is_low():
    results, _ = _run()
    lat = sorted(r.latency_ms for r in results)
    median = lat[len(lat) // 2]
    assert median < 50.0  # regime sub-50ms (tipicamente <2ms)
