"""NEWS2: casos-âncora de escore e escalonamento."""

from datetime import datetime, timezone

from health_buddy.schemas import RiskBand, VitalSample
from health_buddy.vitals.news2 import NEWS2Engine

TS = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _sample(**kw):
    base = dict(patient_id="p", timestamp=TS, hr=72, spo2=98, sbp=120, dbp=78,
                resp_rate=16, temperature=36.7, consciousness="A", supplemental_o2=False)
    base.update(kw)
    return VitalSample(**base)


def test_healthy_is_zero_green():
    r = NEWS2Engine().score(_sample())
    assert r.total == 0
    assert r.band == RiskBand.GREEN
    assert not r.partial


def test_deterioration_is_red():
    r = NEWS2Engine().score(
        _sample(hr=120, spo2=89, supplemental_o2=True, sbp=95, resp_rate=26, temperature=38.5)
    )
    assert r.total >= 7
    assert r.band == RiskBand.RED


def test_single_param_three_triggers_amber():
    r = NEWS2Engine().score(_sample(hr=45))  # pulso ≤40? 45 → score 1; use 40
    r2 = NEWS2Engine().score(_sample(hr=40))
    assert r2.per_parameter["pulse"] == 3
    assert r2.red_score_param == "pulse"
    assert r2.band == RiskBand.AMBER
    assert r2.total < 5


def test_partial_when_missing():
    r = NEWS2Engine().score(_sample(temperature=None, consciousness=None))
    assert r.partial
    assert "temperature" in r.missing
    assert "consciousness" in r.missing
