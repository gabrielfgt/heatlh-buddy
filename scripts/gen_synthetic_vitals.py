"""Gera um CSV sintético no formato eICU vitalPeriodic (para testar o replay real).

Uso: python scripts/gen_synthetic_vitals.py --out data/eicu_demo/synthetic_vitalperiodic.csv
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

from health_buddy.synthetic import generate_cohort


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/eicu_demo/synthetic_vitalperiodic.csv")
    ap.add_argument("--samples", type=int, default=120)
    args = ap.parse_args()

    cohort = generate_cohort(n=args.samples)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    cols = ["patientunitstayid", "observationoffset", "heartrate", "sao2",
            "respiration", "systemicsystolic", "systemicdiastolic", "temperature"]
    n = 0
    with open(out, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for pid, samples in cohort.items():
            t0 = samples[0].timestamp
            for s in samples:
                offset = int((s.timestamp - t0).total_seconds() / 60)
                w.writerow([pid, offset, s.hr, s.spo2, s.resp_rate, s.sbp, s.dbp, s.temperature])
                n += 1
    print(f"Escritas {n} linhas em {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
