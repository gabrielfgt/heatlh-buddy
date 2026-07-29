"""Aplicação FastAPI do Health Buddy (UI clínica).

Local:      python -m health_buddy.cli web
Container:  uvicorn health_buddy.webapp.main:app --host 0.0.0.0 --port 8501

A subida é **fail-fast**: com `HB_ENV=production`, configuração frouxa (segredo
default, senha de demonstração pública, seed de pacientes fictícios) aborta o
processo em vez de virar um sistema clínico com porta aberta. Fora de produção,
os mesmos problemas saem como aviso no log.

Sondas:
  `/healthz` — liveness: o processo responde.
  `/readyz`  — readiness: o banco responde. Devolve também o inventário de
               capacidades, para o operador ver o que está degradado sem entrar
               no container.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from health_buddy import __version__, capabilities
from health_buddy.config import get_settings
from health_buddy.observability.logging import get_logger
from health_buddy.store import db
from health_buddy.webapp.deps import NotAuthenticated
from health_buddy.webapp.routers import analyze, auth, patients

BASE_DIR = Path(__file__).parent
log = get_logger("webapp")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.require_production_ready()  # levanta ConfigurationError se inválido

    db.get_engine(settings)  # cria/migra o schema antes do primeiro request
    report = capabilities.report(settings)

    log.info(
        "startup",
        env=settings.env,
        database=report.database,
        llm=settings.llm_mode,
        speech=settings.speech_mode,
        language=settings.language_mode,
    )
    for cap in report.blocking:
        log.error("capacidade_ausente", capability=cap.key, detail=cap.detail, fix=cap.remediation)
    for cap in report.degraded:
        log.warning("capacidade_degradada", capability=cap.key, detail=cap.detail)
    for problem in report.production_problems:
        log.warning("configuracao_producao", problem=problem)

    from health_buddy.webapp.services import REGISTRY

    seeded = REGISTRY.seed_demo_patients()
    if seeded:
        log.warning("pacientes_demo_criados", n=seeded)

    yield
    # Sem `dispose_engines()` aqui de propósito: o engine é compartilhado por
    # todo o processo e, em SQLite `:memory:`, o pool É o banco — descartá-lo
    # apagaria os dados de quem ainda tem referência ao serviço.
    log.info("shutdown")


settings = get_settings()

app = FastAPI(
    title="Health Buddy",
    version=__version__,
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
)

app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    same_site="lax",
    # Em produção o cookie de sessão clínica só trafega sob TLS (ingress do
    # Container Apps termina HTTPS).
    https_only=settings.is_production,
    max_age=8 * 3600,
)

app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


@app.exception_handler(NotAuthenticated)
async def _redirect_to_login(request: Request, exc: NotAuthenticated):
    return RedirectResponse(url="/login", status_code=303)


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"status": "ok", "version": __version__}


@app.get("/readyz", include_in_schema=False)
def readyz():
    """Readiness + autodiagnóstico. 503 apenas quando não há como atender."""
    db_ok, db_detail = db.healthcheck()
    report = capabilities.report()
    payload = {**report.as_dict(), "version": __version__, "database_status": db_detail}
    ready = db_ok and report.serving_ok
    return JSONResponse(payload, status_code=200 if ready else 503)


app.include_router(auth.router)
app.include_router(patients.router)
app.include_router(analyze.router)
