"""Replayer: simula streaming a partir de séries históricas ou sintéticas.

Lê amostras ordenadas por tempo e as emite numa fila preservando a cadência
RELATIVA entre elas, com aceleração configurável (ex.: 1 min clínico = 10 ms de
wall-clock quando replay_speed=6000). Para testes, `realtime=False` desliga o
sleep e emite tudo instantaneamente.

Inclui um leitor do eICU-CRD Demo (tabela vitalPeriodic) — sem depender de pandas.
"""

from __future__ import annotations

import csv
import time
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from pathlib import Path

from health_buddy.vitals.ingestor import Ingestor
from health_buddy.schemas import VitalSample

# Mapeamento das colunas do eICU vitalPeriodic → campos do VitalSample.
_EICU_MAP = {
    "hr": "heartrate",
    "spo2": "sao2",
    "resp_rate": "respiration",
    "sbp": "systemicsystolic",
    "dbp": "systemicdiastolic",
    "temperature": "temperature",
}


def _to_float(x: str | None) -> float | None:
    if x is None or x == "" or x.strip().lower() in {"nan", "null", "na"}:
        return None
    try:
        return float(x)
    except ValueError:
        return None


def load_eicu_vitalperiodic(
    csv_path: str | Path,
    patient_limit: int | None = None,
    base_time: datetime | None = None,
) -> list[VitalSample]:
    """Carrega o eICU vitalPeriodic como lista de VitalSample ordenada por tempo.

    `observationoffset` (minutos desde a admissão) vira timestamp relativo a `base_time`.
    """
    base = base_time or datetime(2026, 1, 1, tzinfo=timezone.utc)
    samples: list[VitalSample] = []
    seen: set[str] = set()
    with open(csv_path, newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            pid = str(row.get("patientunitstayid", "")).strip()
            if not pid:
                continue
            if patient_limit is not None and pid not in seen and len(seen) >= patient_limit:
                continue
            seen.add(pid)
            offset = _to_float(row.get("observationoffset")) or 0.0
            ts = base + timedelta(minutes=offset)
            samples.append(
                VitalSample(
                    patient_id=pid,
                    timestamp=ts,
                    hr=_to_float(row.get(_EICU_MAP["hr"])),
                    spo2=_to_float(row.get(_EICU_MAP["spo2"])),
                    resp_rate=_to_float(row.get(_EICU_MAP["resp_rate"])),
                    sbp=_to_float(row.get(_EICU_MAP["sbp"])),
                    dbp=_to_float(row.get(_EICU_MAP["dbp"])),
                    temperature=_to_float(row.get(_EICU_MAP["temperature"])),
                    consciousness=None,  # eICU vitalPeriodic não traz AVPU → NEWS2 parcial
                )
            )
    samples.sort(key=lambda s: s.timestamp)
    return samples


class Replayer:
    """Emite amostras numa fila respeitando a cadência temporal (acelerada)."""

    def __init__(self, replay_speed: float = 100.0, realtime: bool = True) -> None:
        self.replay_speed = max(replay_speed, 1e-6)
        self.realtime = realtime

    def replay(self, samples: Iterable[VitalSample], ingestor: Ingestor) -> int:
        samples = sorted(samples, key=lambda s: s.timestamp)
        prev_ts: datetime | None = None
        n = 0
        for s in samples:
            if self.realtime and prev_ts is not None:
                delta_min = (s.timestamp - prev_ts).total_seconds() / 60.0
                wait_s = max(0.0, delta_min * (1.0 / self.replay_speed))
                if wait_s > 0:
                    time.sleep(min(wait_s, 2.0))  # cap para a demo não travar
            ingestor.put(s)
            prev_ts = s.timestamp
            n += 1
        ingestor.close()
        return n
