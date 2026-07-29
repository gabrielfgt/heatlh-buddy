"""Destinos de notificação de alerta clínico.

Um sink faz **uma** coisa: entregar, ou levantar exceção. Ele não decide se
deve entregar, não tenta de novo e não engole falha — isso é do
`AlertDispatcher`, que registra o resultado em `alert_deliveries`.

A versão anterior deste módulo fazia o oposto: `WebhookSink` capturava tudo e
imprimia `[WebhookSink] falha ao enviar`. Pior, importava `requests`, que **não
é dependência do projeto** — então toda entrega falhava com `ModuleNotFoundError`
e ninguém ficava sabendo. Alerta clínico que fracassa em silêncio é da mesma
classe de problema que dado inventado: a tela afirma o que não aconteceu.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from abc import ABC, abstractmethod

from health_buddy.schemas import AlertPayload


def _band(alert: AlertPayload) -> str:
    return alert.band if isinstance(alert.band, str) else alert.band.value


def summarize(alert: AlertPayload) -> str:
    """Linha única legível por humano — o corpo mínimo de qualquer notificação.

    `triage` é opcional no schema: os alertas do `StreamProcessor` (o caminho de
    tempo real dos vitais) nascem sem triagem do LLM. Justamente os mais urgentes,
    então aqui não se pode assumir que ela existe.
    """
    review = "sim" if alert.requires_clinician_review else "não"
    detail = alert.triage.summary if alert.triage else (alert.risk_score.explanation or "—")
    return (
        f"[Health Buddy] Alerta {_band(alert).upper()} — paciente {alert.patient_id} · "
        f"escore {alert.risk_score.score} · revisão clínica: {review} · {detail}"
    )


class NotificationSink(ABC):
    """Destino de alerta. `send` entrega ou levanta — nunca silencia."""

    #: Identifica o destino na trilha de entrega. Sobrescrito pelas subclasses.
    name = "sink"

    @abstractmethod
    def send(self, alert: AlertPayload) -> None: ...


class ConsoleSink(NotificationSink):
    name = "console"

    def send(self, alert: AlertPayload) -> None:
        print(summarize(alert))


class CollectingSink(NotificationSink):
    """Guarda os alertas em memória (dashboard e testes)."""

    name = "memoria"

    def __init__(self) -> None:
        self.alerts: list[AlertPayload] = []

    def send(self, alert: AlertPayload) -> None:
        self.alerts.append(alert)


class WebhookSink(NotificationSink):
    """POST JSON para Teams, Slack ou endpoint próprio.

    O corpo carrega `text` (que Teams e Slack renderizam direto) **e** o alerta
    completo em `alert`, para um consumidor próprio ter o payload estruturado.
    Usa `urllib` da stdlib de propósito: nenhuma dependência nova para uma
    função de uma requisição.
    """

    name = "webhook"

    def __init__(self, url: str, *, timeout_s: float = 5.0) -> None:
        self.url = url
        self.timeout_s = timeout_s

    def send(self, alert: AlertPayload) -> None:
        body = json.dumps(
            {"text": summarize(alert), "alert": alert.model_dump(mode="json")}, ensure_ascii=False
        ).encode()
        req = urllib.request.Request(  # noqa: S310 - URL vem de configuração do operador
            self.url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:  # noqa: S310
            if resp.status >= 300:
                raise urllib.error.HTTPError(self.url, resp.status, "resposta não-2xx", resp.headers, None)


class EmailSink(NotificationSink):
    name = "email"

    def __init__(
        self,
        smtp_host: str,
        to_addr: str,
        from_addr: str = "healthbuddy@hospital.local",
        *,
        timeout_s: float = 5.0,
    ) -> None:
        self.smtp_host = smtp_host
        self.to_addr = to_addr
        self.from_addr = from_addr
        self.timeout_s = timeout_s

    def send(self, alert: AlertPayload) -> None:
        import smtplib
        from email.message import EmailMessage

        host, _, port = self.smtp_host.partition(":")
        msg = EmailMessage()
        msg["Subject"] = f"[Health Buddy] Alerta {_band(alert).upper()} — {alert.patient_id}"
        msg["From"] = self.from_addr
        msg["To"] = self.to_addr
        actions = "\n".join(f"- {a}" for a in (alert.triage.recommended_actions if alert.triage else []))
        msg.set_content(
            f"{summarize(alert)}\n\nCondutas sugeridas:\n{actions}\n\n"
            "Apoio à decisão clínica — não é diagnóstico. Revisão médica obrigatória."
        )
        with smtplib.SMTP(host, int(port or 25), timeout=self.timeout_s) as s:
            s.send_message(msg)
