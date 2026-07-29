"""Roda o grafo de orquestração sobre um caso multimodal e salva o relatório.

Ex.: python scripts/make_synthetic_case.py --patient UTI-001 --out artifacts/relatorio_UTI-001.md
"""

from __future__ import annotations

import argparse
from pathlib import Path

from health_buddy.alerting.sinks import CollectingSink
from health_buddy.config import ARTIFACTS_DIR
from health_buddy.orchestrator.graph import HealthBuddyOrchestrator, OrchestratorContext
from health_buddy.store.audit import AuditTrail
from health_buddy.store.event_store import EventStore
from health_buddy.synthetic.case import build_case_bundle


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--patient", default="UTI-001")
    ap.add_argument("--stable", action="store_true")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    ctx = OrchestratorContext(
        store=EventStore(":memory:"), audit=AuditTrail(":memory:"), sinks=[CollectingSink()]
    )
    orch = HealthBuddyOrchestrator(ctx)
    bundle = build_case_bundle(args.patient, deteriorating=not args.stable)
    final = orch.run(bundle, human_decision="approve")

    out = Path(args.out) if args.out else ARTIFACTS_DIR / f"relatorio_{args.patient}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(final["report"], encoding="utf-8")
    print(f"Banda: {final['band'].upper()} | escore: {final['risk'].score}")
    print(f"Relatório salvo em: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
