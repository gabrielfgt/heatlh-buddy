"""Entrega de alerta à equipe médica.

`sinks` são os destinos, `factory` monta a partir da configuração e `dispatch`
entrega com retentativa, registrando cada tentativa em `alert_deliveries`.
"""

from health_buddy.alerting.dispatch import AlertDispatcher, DeliveryResult, recent_deliveries
from health_buddy.alerting.factory import build_dispatcher, build_sinks, describe_sinks
from health_buddy.alerting.sinks import (
    CollectingSink,
    ConsoleSink,
    EmailSink,
    NotificationSink,
    WebhookSink,
)

__all__ = [
    "AlertDispatcher",
    "CollectingSink",
    "ConsoleSink",
    "DeliveryResult",
    "EmailSink",
    "NotificationSink",
    "WebhookSink",
    "build_dispatcher",
    "build_sinks",
    "describe_sinks",
    "recent_deliveries",
]
