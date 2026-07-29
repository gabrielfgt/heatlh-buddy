"""Monta os destinos de alerta a partir da configuração.

Um lugar só, consumido pela webapp e pela CLI. Antes, a webapp construía o
`OrchestratorContext` sem `sinks` e a CLI plugava um `ConsoleSink` à mão — o
resultado é que o requisito "alertas automáticos para a equipe médica" só
existia no terminal do desenvolvedor.
"""

from __future__ import annotations

from health_buddy.alerting.dispatch import AlertDispatcher
from health_buddy.alerting.sinks import ConsoleSink, EmailSink, NotificationSink, WebhookSink
from health_buddy.config import Settings, get_settings


def build_sinks(settings: Settings | None = None) -> list[NotificationSink]:
    """Destinos configurados. Lista vazia = ninguém é avisado (e `doctor` diz isso)."""
    s = settings or get_settings()
    sinks: list[NotificationSink] = []
    if s.alert_webhook_url:
        sinks.append(WebhookSink(s.alert_webhook_url, timeout_s=s.alert_timeout_s))
    if s.alert_smtp_host and s.alert_email_to:
        sinks.append(
            EmailSink(
                s.alert_smtp_host,
                s.alert_email_to,
                s.alert_email_from,
                timeout_s=s.alert_timeout_s,
            )
        )
    if s.alert_console:
        sinks.append(ConsoleSink())
    return sinks


def build_dispatcher(settings: Settings | None = None, *, persist: bool = True) -> AlertDispatcher:
    s = settings or get_settings()
    return AlertDispatcher(sinks=build_sinks(s), settings=s, persist=persist)


def describe_sinks(settings: Settings | None = None) -> str:
    """Texto curto para `doctor`/UI: quais destinos existem."""
    sinks = build_sinks(settings)
    return ", ".join(sink.name for sink in sinks) if sinks else "nenhum"
