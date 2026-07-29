"""Entrega de alerta — o requisito "alertar a equipe médica".

Antes destes testes o sistema detectava corretamente e não avisava ninguém: a
webapp montava o orquestrador sem destinos e o `WebhookSink` importava `requests`
(que não é dependência do projeto), capturava a exceção e imprimia. O ponto aqui
é fixar a distinção que importa numa auditoria clínica: **houve alerta** e
**alguém foi avisado** são fatos separados, e o segundo tem de ser demonstrável.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from health_buddy import capabilities
from health_buddy.alerting.dispatch import AlertDispatcher, recent_deliveries
from health_buddy.alerting.factory import build_sinks
from health_buddy.alerting.sinks import CollectingSink, NotificationSink, summarize
from health_buddy.config import Settings
from health_buddy.schemas import AlertPayload, PatientRiskScore, RiskBand, TriageDecision
from health_buddy.store import db

_MEM = "sqlite+pysqlite:///:memory:"


def _settings(**kw) -> Settings:
    base = {
        "force_mock_services": False,
        "seed_demo_patients": False,
        "database_url": _MEM,  # mesma URL = mesmo engine em memória da suíte
        "alert_attempts": 1,
        "alert_timeout_s": 0.2,
    }
    return Settings(_env_file=None, **{**base, **kw})


def _alert(patient_id: str = "P-ALERT", band: RiskBand = RiskBand.RED) -> AlertPayload:
    ts = datetime(2026, 7, 28, 12, 0, tzinfo=timezone.utc)
    risk = PatientRiskScore(
        patient_id=patient_id, timestamp=ts, score=9.0, band=band, explanation="deterioração"
    )
    triage = TriageDecision(
        patient_id=patient_id, band=band, priority=1, summary="Acionar time de resposta rápida",
        recommended_actions=["Reavaliar à beira do leito"],
    )
    return AlertPayload(patient_id=patient_id, band=band, risk_score=risk, triage=triage)


class _BrokenSink(NotificationSink):
    name = "quebrado"

    def __init__(self) -> None:
        self.calls = 0

    def send(self, alert):
        self.calls += 1
        raise ConnectionRefusedError("webhook fora do ar")


# --------------------------------------------------------------- configuração
def test_sem_configuracao_nenhum_destino_e_capacidade_reporta_erro():
    s = _settings()
    assert build_sinks(s) == []
    cap = capabilities.report(s).get("alerting")
    assert cap is not None and not cap.ok
    # `required=True`: detectar sem avisar é falha de propósito clínico, não estilo.
    assert cap.required and cap.status == "erro"
    assert "NÃO é notificada" in cap.detail
    assert "ALERT_WEBHOOK_URL" in cap.remediation


def test_webhook_configurado_habilita_a_capacidade():
    s = _settings(alert_webhook_url="https://exemplo.local/hook")
    assert [sink.name for sink in build_sinks(s)] == ["webhook"]
    cap = capabilities.report(s).get("alerting")
    assert cap.ok and "webhook" in cap.detail


def test_email_exige_host_e_destinatario():
    assert build_sinks(_settings(alert_smtp_host="smtp.local:25")) == []
    sinks = build_sinks(_settings(alert_smtp_host="smtp.local:25", alert_email_to="uti@hospital.local"))
    assert [sink.name for sink in sinks] == ["email"]


# ------------------------------------------------------------------- entrega
def test_entrega_bem_sucedida_e_registrada_no_banco():
    s = _settings()
    sink = CollectingSink()
    results = AlertDispatcher(sinks=[sink], settings=s).dispatch(_alert("P-OK"))

    assert len(sink.alerts) == 1
    assert [r.status for r in results] == ["delivered"]
    assert results[0].attempts == 1

    rows = recent_deliveries("P-OK", settings=s)
    assert len(rows) == 1
    assert rows[0]["status"] == "delivered" and rows[0]["sink"] == "memoria"
    assert rows[0]["error"] == ""


def test_falha_de_entrega_nao_levanta_e_fica_registrada():
    s = _settings(alert_attempts=3)
    broken = _BrokenSink()
    results = AlertDispatcher(sinks=[broken], settings=s).dispatch(_alert("P-FAIL"))

    assert broken.calls == 3  # tentou o número configurado de vezes
    assert results[0].status == "failed"
    assert "ConnectionRefusedError" in results[0].error

    rows = recent_deliveries("P-FAIL", settings=s)
    assert rows[0]["status"] == "failed" and rows[0]["attempts"] == 3
    assert "fora do ar" in rows[0]["error"]


def test_um_destino_quebrado_nao_impede_o_outro():
    s = _settings()
    ok, broken = CollectingSink(), _BrokenSink()
    results = AlertDispatcher(sinks=[broken, ok], settings=s).dispatch(_alert("P-MIX"))

    assert len(ok.alerts) == 1
    assert {r.sink: r.status for r in results} == {"quebrado": "failed", "memoria": "delivered"}


def test_banda_minima_red_nao_notifica_amarelo():
    s = _settings(alert_min_band="red")
    sink = CollectingSink()
    dispatcher = AlertDispatcher(sinks=[sink], settings=s)

    assert dispatcher.dispatch(_alert("P-AMBER", RiskBand.AMBER)) == []
    assert sink.alerts == []
    assert dispatcher.dispatch(_alert("P-RED", RiskBand.RED))[0].ok


def test_sem_destino_nada_e_gravado():
    s = _settings()
    assert AlertDispatcher(sinks=[], settings=s).dispatch(_alert("P-VAZIO")) == []
    with db.get_engine(s).connect() as conn:
        stmt = select(db.alert_deliveries).where(db.alert_deliveries.c.patient_id == "P-VAZIO")
        assert conn.execute(stmt).fetchall() == []


# ------------------------------------------------------------------ conteúdo
def test_resumo_funciona_sem_triagem():
    """Alertas do StreamProcessor (tempo real) nascem sem triagem do LLM."""
    alerta = _alert("P-RT")
    alerta.triage = None
    texto = summarize(alerta)
    assert "P-RT" in texto and "RED" in texto and "deterioração" in texto


# -------------------------------------------------------------------- wiring
def test_webapp_monta_o_orquestrador_com_os_destinos_configurados(monkeypatch):
    """O furo original: a webapp construía OrchestratorContext sem `sinks`."""
    monkeypatch.setenv("ALERT_WEBHOOK_URL", "https://exemplo.local/hook")
    from health_buddy.config import reload_settings

    try:
        service_settings = reload_settings()
        from health_buddy.webapp.services import AnalysisService

        svc = AnalysisService(service_settings)
        dispatcher = svc.orchestrator.ctx.dispatcher
        assert dispatcher is not None
        assert [sink.name for sink in dispatcher.sinks] == ["webhook"]
    finally:
        monkeypatch.delenv("ALERT_WEBHOOK_URL", raising=False)
        reload_settings()
