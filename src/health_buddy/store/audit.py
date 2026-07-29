"""Trilha de auditoria append-only.

Em contexto clínico é obrigatório reconstruir POR QUE um alerta foi gerado e QUEM
o revisou. Cada decisão de fusão, triagem do LLM e ação humana vira um registro
imutável com `correlation_id`.

Persistida no mesmo banco do event store (`DATABASE_URL`) — auditoria que morre
no restart do container não é auditoria.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import select

from health_buddy.config import _normalize_db_url, get_settings
from health_buddy.store.db import audit_log, get_engine, iso
from health_buddy.store.event_store import _jsonable


class AuditTrail:
    def __init__(self, db_path: str | Path | None = None) -> None:
        settings = get_settings()
        self.url = _normalize_db_url(str(db_path)) if db_path else settings.sqlalchemy_url
        self.db_path = str(db_path) if db_path else self.url

    @property
    def _engine(self):
        """Resolvido por chamada — ver nota em `EventStore._engine`."""
        return get_engine(url=self.url)

    def record(
        self,
        actor: str,
        action: str,
        payload: dict[str, Any] | None = None,
        patient_id: str | None = None,
        correlation_id: str | None = None,
    ) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                audit_log.insert().values(
                    ts=iso(),
                    patient_id=patient_id,
                    correlation_id=correlation_id,
                    actor=actor,
                    action=action,
                    payload=_jsonable(payload or {}),
                )
            )
            pk = result.inserted_primary_key
            return int(pk[0]) if pk and pk[0] is not None else 0

    def history(self, patient_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        q = select(audit_log)
        if patient_id:
            q = q.where(audit_log.c.patient_id == patient_id)
        q = q.order_by(audit_log.c.ts.desc(), audit_log.c.id.desc()).limit(limit)
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(q).mappings()]

    def close(self) -> None:
        """No-op: engine compartilhado (ver `store/db.py`)."""
