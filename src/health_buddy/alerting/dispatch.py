"""Entrega de alerta com prova de entrega.

Separa dois fatos que a versão anterior confundia: **o alerta foi disparado** (o
grafo chegou ao nó `alerting`) e **a equipe médica foi avisada** (algum destino
aceitou a mensagem). O primeiro é determinístico e local; o segundo depende de
rede alheia e pode falhar.

Cada tentativa vira uma linha em `alert_deliveries`, e o resultado sobe até a
tela. Um webhook fora do ar aparece como falha vermelha na ficha do paciente —
não como silêncio.

Garantias:
- **nunca levanta** para o grafo: perder a análise clínica porque um webhook caiu
  seria trocar um problema por outro pior;
- **tempo limitado**: os destinos são tentados em paralelo, então o custo total é
  o do destino mais lento (`alert_timeout_s * alert_attempts`), não a soma;
- **nunca finge**: sem destino configurado, o resultado é uma lista vazia e a
  capacidade `alerting` reporta que ninguém foi avisado.

Não há deduplicação: recalcular a fusão de um paciente em banda de alerta notifica
de novo, de propósito — um reprocessamento com dado novo é um alerta novo. A
decisão humana (`apply_decision`) não repassa pelo grafo, então aprovar ou
descartar não re-notifica.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from sqlalchemy import desc, insert, select

from health_buddy.alerting.sinks import NotificationSink
from health_buddy.config import Settings, get_settings
from health_buddy.observability.logging import get_logger
from health_buddy.schemas import AlertPayload, RiskBand
from health_buddy.store import db

log = get_logger("alerting.dispatch")

_BACKOFF_S = 0.5


@dataclass
class DeliveryResult:
    sink: str
    status: str  # "delivered" | "failed"
    attempts: int = 1
    latency_ms: float = 0.0
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "delivered"

    def as_dict(self) -> dict:
        return {
            "sink": self.sink,
            "status": self.status,
            "attempts": self.attempts,
            "latency_ms": round(self.latency_ms, 1),
            "error": self.error,
        }


@dataclass
class AlertDispatcher:
    """Entrega um `AlertPayload` a todos os destinos e registra o resultado."""

    sinks: list[NotificationSink] = field(default_factory=list)
    settings: Settings | None = None
    persist: bool = True

    @property
    def _s(self) -> Settings:
        return self.settings or get_settings()

    def should_notify(self, band: RiskBand | str) -> bool:
        b = band if isinstance(band, RiskBand) else RiskBand(band)
        return b.rank >= RiskBand(self._s.alert_min_band).rank

    def dispatch(self, alert: AlertPayload) -> list[DeliveryResult]:
        band = alert.band if isinstance(alert.band, RiskBand) else RiskBand(alert.band)
        if not self.sinks or not self.should_notify(band):
            return []

        attempts = max(1, self._s.alert_attempts)
        if len(self.sinks) == 1:
            results = [self._deliver(self.sinks[0], alert, attempts)]
        else:
            with ThreadPoolExecutor(max_workers=min(4, len(self.sinks))) as pool:
                results = list(pool.map(lambda s: self._deliver(s, alert, attempts), self.sinks))

        self._record(alert.patient_id, band.value, results)
        for r in results:
            if r.ok:
                log.info("alerta_entregue", patient_id=alert.patient_id, sink=r.sink, band=band.value)
            else:
                log.error(
                    "alerta_nao_entregue",
                    patient_id=alert.patient_id,
                    sink=r.sink,
                    band=band.value,
                    attempts=r.attempts,
                    error=r.error,
                )
        return results

    def _deliver(self, sink: NotificationSink, alert: AlertPayload, attempts: int) -> DeliveryResult:
        started = time.monotonic()
        last_error = ""
        for attempt in range(1, attempts + 1):
            try:
                sink.send(alert)
                return DeliveryResult(
                    sink=sink.name,
                    status="delivered",
                    attempts=attempt,
                    latency_ms=(time.monotonic() - started) * 1000,
                )
            except Exception as exc:  # noqa: BLE001 - qualquer falha de rede/SDK é registrada
                last_error = f"{type(exc).__name__}: {exc}"
                if attempt < attempts:
                    time.sleep(_BACKOFF_S * attempt)
        return DeliveryResult(
            sink=sink.name,
            status="failed",
            attempts=attempts,
            latency_ms=(time.monotonic() - started) * 1000,
            error=last_error[:500],
        )

    def _record(self, patient_id: str, band: str, results: list[DeliveryResult]) -> None:
        if not self.persist or not results:
            return
        rows = [
            {
                "patient_id": patient_id,
                "created_at": db.iso(),
                "band": band,
                "sink": r.sink,
                "status": r.status,
                "attempts": r.attempts,
                "latency_ms": r.latency_ms,
                "error": r.error,
            }
            for r in results
        ]
        try:
            with db.get_engine(self.settings).begin() as conn:
                conn.execute(insert(db.alert_deliveries), rows)
        except Exception as exc:  # noqa: BLE001 - trilha é importante, mas não derruba o alerta
            log.error("registro_de_entrega_falhou", patient_id=patient_id, error=str(exc))


def recent_deliveries(patient_id: str, limit: int = 8, settings: Settings | None = None) -> list[dict]:
    """Últimas tentativas de entrega do paciente, para a ficha clínica."""
    stmt = (
        select(db.alert_deliveries)
        .where(db.alert_deliveries.c.patient_id == patient_id)
        .order_by(desc(db.alert_deliveries.c.created_at), desc(db.alert_deliveries.c.id))
        .limit(limit)
    )
    try:
        with db.get_engine(settings).connect() as conn:
            return [dict(row._mapping) for row in conn.execute(stmt)]
    except Exception as exc:  # noqa: BLE001 - a ficha renderiza sem a trilha se o banco tossir
        log.warning("leitura_de_entregas_falhou", patient_id=patient_id, error=str(exc))
        return []
