"""CLI do Health Buddy.

Uso:
    health-buddy doctor             # diagnostica a configuração (o que funciona e o que falta)
    health-buddy demo               # roda o caso multimodal completo e imprime o relatório
    health-buddy vitals [--eicu CSV]# roda o núcleo de tempo real (replay) e mostra alertas/latência
    health-buddy web                # sobe a UI clínica
    health-buddy version
"""

from __future__ import annotations

import argparse
import statistics
import sys


def _cmd_vitals(args: argparse.Namespace) -> int:
    from health_buddy.vitals.ingestor import InMemoryQueueIngestor
    from health_buddy.vitals.replayer import Replayer, load_eicu_vitalperiodic
    from health_buddy.vitals.stream_processor import StreamProcessor

    if args.eicu:
        samples = load_eicu_vitalperiodic(args.eicu, patient_limit=args.patients)
    else:
        from health_buddy.synthetic import generate_cohort

        cohort = generate_cohort(n=args.samples)
        samples = sorted(
            [s for lst in cohort.values() for s in lst], key=lambda s: (s.timestamp, s.patient_id)
        )

    alerts = []
    sp = StreamProcessor(on_alert=lambda a: alerts.append(a))
    ing = InMemoryQueueIngestor()
    Replayer(realtime=False).replay(samples, ing)
    results = sp.run(ing)

    lat = sorted(r.latency_ms for r in results)
    print(f"amostras: {len(results)} | pacientes: {len({r.sample.patient_id for r in results})}")
    print(f"latência mediana/p95 (ms): {statistics.median(lat):.3f} / {lat[int(len(lat)*0.95)]:.3f}")
    print(f"alertas: {len(alerts)}")
    for a in alerts:
        print(f"  {a.status:10s} {a.patient_id} banda={a.band.value} "
              f"escore={a.risk_score.score} override={a.risk_score.hard_override}")
    return 0


def _cmd_demo(args: argparse.Namespace) -> int:
    from health_buddy.alerting.dispatch import AlertDispatcher
    from health_buddy.alerting.factory import build_sinks
    from health_buddy.alerting.sinks import ConsoleSink
    from health_buddy.orchestrator.graph import HealthBuddyOrchestrator, OrchestratorContext
    from health_buddy.store.audit import AuditTrail
    from health_buddy.store.event_store import EventStore
    from health_buddy.synthetic.case import build_case_bundle

    # Os destinos configurados também valem aqui, mais o console para o demo ser
    # visível. `persist=False`: o demo usa stores em memória e não deve sujar a
    # trilha de entregas do banco real.
    sinks = build_sinks()
    if not any(s.name == "console" for s in sinks):
        sinks.append(ConsoleSink())
    ctx = OrchestratorContext(
        store=EventStore(":memory:"),
        audit=AuditTrail(":memory:"),
        dispatcher=AlertDispatcher(sinks=sinks, persist=False),
    )
    orch = HealthBuddyOrchestrator(ctx)
    bundle = build_case_bundle(args.patient, deteriorating=not args.stable)

    print(f"== Executando caso multimodal para {args.patient} ==\n")
    final = orch.run(bundle, human_decision=None)
    print(f"\nBanda: {final['band'].upper()} | escore de fusão: {final['risk'].score} "
          f"| contribuições: {final['risk'].contributions}")
    print(f"Guardrail OK: {final['guardrail_ok']} | citações: {final['triage'].citations}\n")
    print(final["report"])

    if final["band"] in {"amber", "red"}:
        deliveries = final.get("deliveries") or []
        if deliveries:
            for d in deliveries:
                mark = "✅" if d["status"] == "delivered" else "❌"
                extra = f" — {d['error']}" if d["error"] else ""
                print(f"  {mark} entrega via {d['sink']} ({d['attempts']}x, {d['latency_ms']:.0f} ms){extra}")
        else:
            print("  ⚠️  nenhum destino externo configurado: a equipe médica NÃO foi notificada.")
        print("\n== Human-in-the-loop: clínico aprova ==")
        approved = orch.run(bundle, human_decision="approve")
        print(f"Status do alerta: {approved['alert'].status} | finalizado: {approved['finalized']}")
    return 0


def _cmd_web(args: argparse.Namespace) -> int:
    import uvicorn

    from health_buddy.webapp.security import demo_credentials

    creds = demo_credentials()
    hint = f"  ·  login: {creds[0]} / {creds[1]}" if creds else "  ·  login: credenciais do ambiente"
    print(f"UI clínica em http://{args.host}:{args.port}{hint}")
    uvicorn.run("health_buddy.webapp.main:app", host=args.host, port=args.port, reload=args.reload)
    return 0


_MARK = {"ok": "✅", "degradado": "⚠️ ", "erro": "❌"}


def _cmd_doctor(args: argparse.Namespace) -> int:
    """Diagnóstico de configuração — o primeiro comando a rodar num ambiente novo."""
    import json

    from health_buddy import capabilities
    from health_buddy.config import get_settings
    from health_buddy.store import db

    settings = get_settings()
    rep = capabilities.report(settings)

    if args.json:
        db_ok, db_detail = db.healthcheck()
        print(json.dumps({**rep.as_dict(), "database_status": db_detail, "db_ok": db_ok},
                         ensure_ascii=False, indent=2))
        return 0 if (rep.ready and db_ok) else 1

    print(f"\nHealth Buddy · ambiente: {settings.env}")
    print(f"banco: {rep.database}\n")
    print("Provedores")
    print(f"  LLM     : {settings.llm_mode}")
    print(f"  Fala    : {settings.speech_mode}")
    print(f"  Idioma  : {settings.language_mode}\n")
    print("Capacidades")
    for cap in rep.capabilities:
        print(f"  {_MARK[cap.status]} {cap.label}")
        print(f"       {cap.detail}")
        if cap.remediation:
            print(f"       → {cap.remediation}")
    if rep.production_problems:
        print("\nPendências para produção")
        for p in rep.production_problems:
            print(f"  ⚠️  {p}")

    db_ok, db_detail = db.healthcheck()
    print(f"\nConexão com o banco: {'ok' if db_ok else 'FALHOU — ' + db_detail}")
    verdict = "pronto para uso clínico" if (rep.ready and db_ok) else "com capacidades ausentes"
    print(f"Veredito: {verdict}\n")
    return 0 if (rep.ready and db_ok) else 1


def _cmd_version(_: argparse.Namespace) -> int:
    from health_buddy import __version__

    print(f"health-buddy {__version__}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="health-buddy", description="Monitoramento clínico multimodal (MVP)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_demo = sub.add_parser("demo", help="roda o caso multimodal completo")
    p_demo.add_argument("--patient", default="UTI-001")
    p_demo.add_argument("--stable", action="store_true", help="caso sem deterioração")
    p_demo.set_defaults(func=_cmd_demo)

    p_vit = sub.add_parser("vitals", help="núcleo de tempo real (replay)")
    p_vit.add_argument("--eicu", help="caminho do CSV vitalPeriodic do eICU-CRD Demo")
    p_vit.add_argument("--patients", type=int, default=None, help="limite de pacientes (eICU)")
    p_vit.add_argument("--samples", type=int, default=120, help="amostras/paciente (sintético)")
    p_vit.set_defaults(func=_cmd_vitals)

    p_doc = sub.add_parser("doctor", help="diagnostica a configuração (provedores, banco, extras)")
    p_doc.add_argument("--json", action="store_true", help="saída em JSON (para CI/monitoração)")
    p_doc.set_defaults(func=_cmd_doctor)

    p_web = sub.add_parser("web", help="sobe a UI clínica (FastAPI/uvicorn)")
    p_web.add_argument("--host", default="127.0.0.1")
    p_web.add_argument("--port", type=int, default=8000)
    p_web.add_argument("--reload", action="store_true")
    p_web.set_defaults(func=_cmd_web)

    p_ver = sub.add_parser("version")
    p_ver.set_defaults(func=_cmd_version)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
