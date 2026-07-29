"""Estatística robusta: baseline individual detecta spike, ignora estável."""

from health_buddy.vitals.robust_stats import RobustBaseline


def test_stable_series_no_anomaly():
    bl = RobustBaseline(min_samples=10, z_threshold=3.5)
    reading = None
    for v in [72, 71, 73, 72, 70, 74, 72, 71, 73, 72, 71, 72]:
        reading = bl.update("hr", v)
    assert reading is not None
    assert not reading.is_anomaly


def test_spike_is_flagged():
    bl = RobustBaseline(min_samples=10, z_threshold=3.5)
    for v in [72, 71, 73, 72, 70, 74, 72, 71, 73, 72]:
        bl.update("hr", v)
    reading = bl.update("hr", 130)  # spike claro
    assert reading.is_anomaly
    assert reading.robust_z > 3.5
