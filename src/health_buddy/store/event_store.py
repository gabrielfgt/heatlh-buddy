"""Event store canônico — a fronteira única de fusão multimodal.

Todo domínio (vitais, vídeo, áudio, prescrições) grava `HealthEvent` aqui, e a
orquestração/fusão lê a partir daqui. Roda em SQLite ou PostgreSQL pelo mesmo
código (ver `store/db.py`).

Append-only por contrato: não há UPDATE nem DELETE. Um evento clínico registrado
não é reescrito.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select

from health_buddy.config import _normalize_db_url, get_settings
from health_buddy.schemas import HealthEvent, Modality, Severity
from health_buddy.store.db import from_iso, get_engine, health_events, iso, jsonable

# Nome histórico usado por outros módulos do store.
_jsonable = jsonable


class EventStore:
    """Store append-only de `HealthEvent`.

    `db_path` aceita uma URL SQLAlchemy, um caminho de arquivo ou `":memory:"`
    (compatibilidade com o MVP). Sem argumento, usa `DATABASE_URL` das settings —
    que é o caminho de produção.
    """

    def __init__(self, db_path: str | Path | None = None) -> None:
        settings = get_settings()
        self.url = _normalize_db_url(str(db_path)) if db_path else settings.sqlalchemy_url
        self.db_path = str(db_path) if db_path else self.url

    @property
    def _engine(self):
        """Resolvido por chamada, não guardado.

        Guardar o engine numa instância de vida longa (o serviço da webapp é
        module-level) fazia um `dispose()` deixar o objeto com um pool morto.
        `get_engine` é um lookup em dicionário e garante o schema.
        """
        return get_engine(url=self.url)

    # ------------------------------------------------------------------ write
    def append(self, event: HealthEvent) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(health_events.insert().values(**_to_row(event)))
            pk = result.inserted_primary_key
            return int(pk[0]) if pk and pk[0] is not None else 0

    def extend(self, events: Iterable[HealthEvent]) -> int:
        rows = [_to_row(e) for e in events]
        if not rows:
            return 0
        with self._engine.begin() as conn:
            conn.execute(health_events.insert(), rows)
        return len(rows)

    # ------------------------------------------------------------------- read
    def events_for(
        self,
        patient_id: str,
        since: datetime | None = None,
        until: datetime | None = None,
        modality: Modality | None = None,
    ) -> list[HealthEvent]:
        q = select(health_events).where(health_events.c.patient_id == patient_id)
        if since is not None:
            q = q.where(health_events.c.ts >= iso(since))
        if until is not None:
            q = q.where(health_events.c.ts <= iso(until))
        if modality is not None:
            q = q.where(health_events.c.modality == modality.value)
        q = q.order_by(health_events.c.ts.asc(), health_events.c.id.asc())
        with self._engine.connect() as conn:
            return [_to_event(r) for r in conn.execute(q).mappings()]

    def window(self, patient_id: str, minutes: float, now: datetime | None = None) -> list[HealthEvent]:
        """Eventos das últimas `minutes` — a correlação temporal usada na fusão."""
        now = now or datetime.now(timezone.utc)
        return self.events_for(patient_id, since=now - timedelta(minutes=minutes), until=now)

    def recent(self, patient_id: str, limit: int = 50) -> list[HealthEvent]:
        q = (
            select(health_events)
            .where(health_events.c.patient_id == patient_id)
            .order_by(health_events.c.ts.desc(), health_events.c.id.desc())
            .limit(limit)
        )
        with self._engine.connect() as conn:
            rows = list(conn.execute(q).mappings())
        return [_to_event(r) for r in reversed(rows)]

    def patients(self) -> list[str]:
        q = select(health_events.c.patient_id).distinct().order_by(health_events.c.patient_id)
        with self._engine.connect() as conn:
            return [r[0] for r in conn.execute(q)]

    def count(self) -> int:
        from sqlalchemy import func

        with self._engine.connect() as conn:
            return int(conn.execute(select(func.count()).select_from(health_events)).scalar_one())

    def close(self) -> None:
        """No-op: o engine é compartilhado e gerenciado por `store/db.py`."""


# --------------------------------------------------------------------------- #
# Serialização
# --------------------------------------------------------------------------- #
def _to_row(event: HealthEvent) -> dict:
    return {
        "patient_id": event.patient_id,
        "modality": event.modality.value if isinstance(event.modality, Modality) else str(event.modality),
        "ts": iso(event.timestamp),
        "event_type": event.event_type,
        "severity": event.severity.value if isinstance(event.severity, Severity) else str(event.severity),
        "confidence": float(event.confidence),
        "source": event.source,
        "metrics": jsonable(event.metrics),
        "explanation": event.explanation,
        "evidence_uri": event.evidence_uri,
    }


def _to_event(row) -> HealthEvent:
    return HealthEvent(
        patient_id=row["patient_id"],
        modality=Modality(row["modality"]),
        timestamp=from_iso(row["ts"]),
        event_type=row["event_type"],
        severity=Severity(row["severity"]),
        confidence=row["confidence"],
        source=row["source"],
        metrics=row["metrics"] or {},
        explanation=row["explanation"],
        evidence_uri=row["evidence_uri"],
    )


