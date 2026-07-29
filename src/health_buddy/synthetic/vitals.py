"""Sinais vitais sintéticos com episódios de deterioração controlados.

Modela um baseline estável por paciente + ruído, e (opcionalmente) uma
deterioração progressiva a partir de um ponto: SpO2 caindo, HR/FR subindo, PA
caindo, febre — o padrão clínico de deterioração que o NEWS2 detecta.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np

from health_buddy.schemas import VitalSample

_BASE = datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc)


def generate_patient_vitals(
    patient_id: str,
    n: int = 180,
    deteriorate_from: int | None = None,
    seed: int = 0,
    start: datetime | None = None,
    interval_min: float = 1.0,
    baseline: dict[str, float] | None = None,
) -> list[VitalSample]:
    rng = np.random.default_rng(seed)
    start = start or _BASE
    b = {"hr": 72.0, "spo2": 97.0, "sbp": 122.0, "dbp": 78.0, "rr": 16.0, "temp": 36.7}
    if baseline:
        b.update(baseline)

    samples: list[VitalSample] = []
    for i in range(n):
        ts = start + timedelta(minutes=i * interval_min)
        hr = b["hr"] + rng.normal(0, 2.0)
        spo2 = b["spo2"] + rng.normal(0, 0.5)
        sbp = b["sbp"] + rng.normal(0, 3.0)
        dbp = b["dbp"] + rng.normal(0, 2.0)
        rr = b["rr"] + rng.normal(0, 0.6)
        temp = b["temp"] + rng.normal(0, 0.05)
        on_o2 = False

        if deteriorate_from is not None and i >= deteriorate_from:
            span = max(1, n - deteriorate_from)
            prog = min(1.0, (i - deteriorate_from) / span)
            hr += 48 * prog
            spo2 -= 13 * prog
            rr += 13 * prog
            sbp -= 28 * prog
            temp += 1.9 * prog
            on_o2 = prog > 0.5

        samples.append(
            VitalSample(
                patient_id=patient_id,
                timestamp=ts,
                hr=round(float(hr), 1),
                spo2=round(float(min(100.0, spo2)), 1),
                sbp=round(float(sbp), 1),
                dbp=round(float(dbp), 1),
                resp_rate=round(float(rr), 1),
                temperature=round(float(temp), 1),
                consciousness="A",
                supplemental_o2=on_o2,
            )
        )
    return samples


def generate_cohort(
    n: int = 180, interval_min: float = 1.0, start: datetime | None = None
) -> dict[str, list[VitalSample]]:
    """3 pacientes de UTI: 1 deteriorando (sepse-like), 2 estáveis."""
    return {
        "UTI-001": generate_patient_vitals(
            "UTI-001", n=n, deteriorate_from=int(n * 0.55), seed=1, interval_min=interval_min, start=start
        ),
        "UTI-002": generate_patient_vitals(
            "UTI-002", n=n, deteriorate_from=None, seed=2, interval_min=interval_min, start=start,
            baseline={"hr": 68.0, "spo2": 98.0},
        ),
        "UTI-003": generate_patient_vitals(
            "UTI-003", n=n, deteriorate_from=None, seed=3, interval_min=interval_min, start=start,
            baseline={"hr": 80.0, "sbp": 128.0},
        ),
    }
