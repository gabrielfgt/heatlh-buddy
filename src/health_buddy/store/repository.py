"""Repositório do prontuário — pacientes, análises e fusão persistidos.

Substitui o registry em memória do MVP. Consequências práticas:

- o estado sobrevive ao restart do container;
- várias réplicas do Container Apps compartilham o mesmo prontuário;
- a trilha de auditoria e as análises viram registro, não cache de processo.

Divisão de responsabilidade de cada análise gravada:
- `events`      — lista canônica de `HealthEvent` (JSON);
- `view`        — exatamente o que a UI renderiza, já normalizado (JSON);
- `arrays`      — `landmarks`/`waveform` em `.npz` comprimido, insumo da fusão;
- `provenance`  — de onde saiu cada componente (medido? qual provedor? sintético?).

`provenance` é o que impede o sistema de apresentar dado sintético como medido.
"""

from __future__ import annotations

import io
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import numpy as np
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from health_buddy.config import Settings, get_settings
from health_buddy.schemas import HealthEvent
from health_buddy.store.db import (
    analysis_runs,
    from_iso,
    fusion_results,
    get_engine,
    iso,
    jsonable,
    patients,
)

MODALITY_ORDER = ("video", "audio", "vital", "prescription")
_HISTORY_LIMIT = 24


# --------------------------------------------------------------------------- #
# Modelos de leitura (o que a UI consome)
# --------------------------------------------------------------------------- #
@dataclass
class AnalysisRun:
    id: str
    modality: str  # video | audio | vital
    title: str
    subtitle: str
    created_at: datetime
    source_kind: str  # upload | record | csv | example
    demo: bool
    engine: str
    events: list[HealthEvent] = field(default_factory=list)
    ai_analysis: str = ""
    view: dict[str, Any] = field(default_factory=dict)
    provenance: dict[str, str] = field(default_factory=dict)
    _arrays_blob: bytes | None = field(default=None, repr=False)
    _arrays: dict[str, np.ndarray] | None = field(default=None, repr=False)

    @property
    def arrays(self) -> dict[str, np.ndarray]:
        """Arrays NumPy da análise, desempacotados sob demanda."""
        if self._arrays is None:
            self._arrays = unpack_arrays(self._arrays_blob)
        return self._arrays

    @property
    def provenance_notes(self) -> list[str]:
        """Linhas legíveis de proveniência, para exibir junto da análise."""
        return [f"{k}: {v}" for k, v in self.provenance.items() if v]


@dataclass
class PatientRecord:
    id: str
    name: str
    age: int | None
    sex: str
    record_number: str
    reason: str
    created_at: datetime
    runs: dict[str, AnalysisRun] = field(default_factory=dict)  # última por modalidade
    history: list[AnalysisRun] = field(default_factory=list)  # todas, mais nova 1ª
    fusion: dict[str, Any] | None = None

    @property
    def modalities(self) -> list[str]:
        return [m for m in MODALITY_ORDER if m in self.runs]

    @property
    def can_fuse(self) -> bool:
        return len(self.runs) >= 2


# --------------------------------------------------------------------------- #
# Empacotamento de arrays
# --------------------------------------------------------------------------- #
def pack_arrays(arrays: dict[str, np.ndarray] | None) -> bytes | None:
    if not arrays:
        return None
    buf = io.BytesIO()
    np.savez_compressed(buf, **{k: np.asarray(v) for k, v in arrays.items()})
    return buf.getvalue()


def unpack_arrays(blob: bytes | None) -> dict[str, np.ndarray]:
    if not blob:
        return {}
    with np.load(io.BytesIO(blob), allow_pickle=False) as data:
        return {k: data[k] for k in data.files}


# --------------------------------------------------------------------------- #
# Repositório
# --------------------------------------------------------------------------- #
class PatientRepository:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    @property
    def _engine(self):
        """Resolvido por chamada — ver nota em `EventStore._engine`."""
        return get_engine(self.settings)

    # ================================================================== CRUD
    def create_patient(
        self,
        *,
        name: str,
        age: int | None,
        sex: str,
        record_number: str = "",
        reason: str = "",
    ) -> PatientRecord:
        """Insere com ID sequencial legível, retentando em caso de corrida."""
        created = datetime.now(timezone.utc)
        row = {
            "name": name.strip() or "Sem nome",
            "age": age,
            "sex": sex or "—",
            "record_number": record_number.strip(),
            "reason": reason.strip(),
            "created_at": iso(created),
            "deleted": False,
        }
        for _ in range(6):
            pid = self._next_patient_id()
            try:
                with self._engine.begin() as conn:
                    conn.execute(patients.insert().values(id=pid, **row))
            except IntegrityError:
                continue  # outra réplica levou este ID; tenta o próximo
            return PatientRecord(
                id=pid,
                name=row["name"],
                age=age,
                sex=row["sex"],
                record_number=row["record_number"],
                reason=row["reason"],
                created_at=created,
            )
        # Último recurso: ID não sequencial, mas garantidamente único.
        pid = f"P-{uuid.uuid4().hex[:8]}"
        with self._engine.begin() as conn:
            conn.execute(patients.insert().values(id=pid, **row))
        return PatientRecord(
            id=pid,
            name=row["name"],
            age=age,
            sex=row["sex"],
            record_number=row["record_number"],
            reason=row["reason"],
            created_at=created,
        )

    def _next_patient_id(self) -> str:
        with self._engine.connect() as conn:
            ids = conn.execute(select(patients.c.id)).scalars().all()
        highest = 0
        for pid in ids:
            if pid.startswith("P-") and pid[2:].isdigit():
                highest = max(highest, int(pid[2:]))
        return f"P-{highest + 1:04d}"

    def get_patient(self, patient_id: str, *, with_runs: bool = True) -> PatientRecord | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                select(patients).where(patients.c.id == patient_id, patients.c.deleted.is_(False))
            ).mappings().first()
            if row is None:
                return None
            rec = _to_record(row)
            if with_runs:
                self._hydrate_runs(conn, rec)
                self._hydrate_fusion(conn, rec)
        return rec

    def list_patients(self, limit: int = 500) -> list[PatientRecord]:
        """Lista para a grade — traz o resumo das análises, não os arrays."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(patients)
                .where(patients.c.deleted.is_(False))
                .order_by(patients.c.created_at.desc())
                .limit(limit)
            ).mappings().all()
            records = [_to_record(r) for r in rows]
            if not records:
                return []
            ids = [r.id for r in records]
            run_rows = conn.execute(
                select(
                    analysis_runs.c.id,
                    analysis_runs.c.patient_id,
                    analysis_runs.c.modality,
                    analysis_runs.c.created_at,
                    analysis_runs.c.demo,
                    analysis_runs.c.title,
                    analysis_runs.c.subtitle,
                    analysis_runs.c.engine,
                    analysis_runs.c.provenance,
                )
                .where(analysis_runs.c.patient_id.in_(ids))
                .order_by(analysis_runs.c.created_at.desc())
            ).mappings().all()
            by_patient: dict[str, list[dict]] = {}
            for r in run_rows:
                by_patient.setdefault(r["patient_id"], []).append(dict(r))
            fusion_rows = conn.execute(
                select(fusion_results).where(fusion_results.c.patient_id.in_(ids))
            ).mappings().all()
            bands = {r["patient_id"]: r["band"] for r in fusion_rows}

        for rec in records:
            for raw in by_patient.get(rec.id, []):
                run = AnalysisRun(
                    id=raw["id"],
                    modality=raw["modality"],
                    title=raw["title"],
                    subtitle=raw["subtitle"],
                    created_at=from_iso(raw["created_at"]),
                    source_kind="",
                    demo=bool(raw["demo"]),
                    engine=raw["engine"],
                    provenance=raw["provenance"] or {},
                )
                rec.history.append(run)
                rec.runs.setdefault(run.modality, run)
            if rec.id in bands:
                rec.fusion = {"band": bands[rec.id]}
        return records

    def update_patient(self, patient_id: str, **fields) -> PatientRecord | None:
        allowed = {
            k: v
            for k, v in fields.items()
            if k in {"name", "age", "sex", "record_number", "reason"} and v is not None
        }
        if allowed:
            with self._engine.begin() as conn:
                conn.execute(
                    patients.update().where(patients.c.id == patient_id).values(**allowed)
                )
        return self.get_patient(patient_id)

    def delete_patient(self, patient_id: str) -> bool:
        """Soft delete do paciente + remoção das análises vinculadas.

        O paciente vira `deleted` (a auditoria referencia o ID e não pode ficar
        órfã), mas as análises e a fusão são apagadas — mídia derivada não deve
        sobreviver ao pedido de exclusão.
        """
        with self._engine.begin() as conn:
            existing = conn.execute(
                select(patients.c.id).where(patients.c.id == patient_id, patients.c.deleted.is_(False))
            ).first()
            if existing is None:
                return False
            conn.execute(delete(analysis_runs).where(analysis_runs.c.patient_id == patient_id))
            conn.execute(delete(fusion_results).where(fusion_results.c.patient_id == patient_id))
            conn.execute(patients.update().where(patients.c.id == patient_id).values(deleted=True))
        return True

    def count_patients(self) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    select(func.count()).select_from(patients).where(patients.c.deleted.is_(False))
                ).scalar_one()
            )

    # ================================================================== runs
    def save_run(
        self,
        patient_id: str,
        *,
        modality: str,
        title: str,
        subtitle: str,
        source_kind: str,
        demo: bool,
        engine: str,
        events: list[HealthEvent],
        ai_analysis: str,
        view: dict[str, Any],
        provenance: dict[str, str],
        arrays: dict[str, np.ndarray] | None = None,
        created_at: datetime | None = None,
    ) -> AnalysisRun:
        created = created_at or datetime.now(timezone.utc)
        run_id = f"{modality}-{uuid.uuid4().hex[:12]}"
        blob = pack_arrays(arrays)
        # `view`/`metrics` nascem em NumPy: normalizar antes de encostar na coluna JSON.
        safe_view = jsonable(view)
        safe_events = jsonable([e.model_dump(mode="json") for e in events])
        with self._engine.begin() as conn:
            conn.execute(
                analysis_runs.insert().values(
                    id=run_id,
                    patient_id=patient_id,
                    modality=modality,
                    title=title,
                    subtitle=subtitle,
                    created_at=iso(created),
                    source_kind=source_kind,
                    demo=demo,
                    engine=engine,
                    provenance=jsonable(provenance),
                    events=safe_events,
                    ai_analysis=ai_analysis,
                    view=safe_view,
                    arrays=blob,
                )
            )
            # Nova análise invalida a fusão anterior (ela deixou de refletir o caso).
            conn.execute(delete(fusion_results).where(fusion_results.c.patient_id == patient_id))
            self._prune_history(conn, patient_id)
        return AnalysisRun(
            id=run_id,
            modality=modality,
            title=title,
            subtitle=subtitle,
            created_at=created,
            source_kind=source_kind,
            demo=demo,
            engine=engine,
            events=list(events),
            ai_analysis=ai_analysis,
            view=safe_view,
            provenance=provenance,
            _arrays_blob=blob,
        )

    def _prune_history(self, conn, patient_id: str) -> None:
        """Mantém no máximo `_HISTORY_LIMIT` análises por paciente.

        Sem isso os BLOBs de waveform/landmarks crescem sem teto — foi um dos
        vazamentos do registry em memória.
        """
        keep = conn.execute(
            select(analysis_runs.c.id)
            .where(analysis_runs.c.patient_id == patient_id)
            .order_by(analysis_runs.c.created_at.desc())
            .limit(_HISTORY_LIMIT)
        ).scalars().all()
        if len(keep) < _HISTORY_LIMIT:
            return
        conn.execute(
            delete(analysis_runs).where(
                analysis_runs.c.patient_id == patient_id,
                analysis_runs.c.id.notin_(keep),
            )
        )

    def _hydrate_runs(self, conn, rec: PatientRecord) -> None:
        rows = conn.execute(
            select(analysis_runs)
            .where(analysis_runs.c.patient_id == rec.id)
            .order_by(analysis_runs.c.created_at.desc())
        ).mappings().all()
        for row in rows:
            run = _to_run(row)
            rec.history.append(run)
            rec.runs.setdefault(run.modality, run)  # a 1ª de cada modalidade é a mais nova

    # ================================================================ fusão
    def save_fusion(self, patient_id: str, band: str, payload: dict[str, Any]) -> None:
        with self._engine.begin() as conn:
            conn.execute(delete(fusion_results).where(fusion_results.c.patient_id == patient_id))
            conn.execute(
                fusion_results.insert().values(
                    patient_id=patient_id, created_at=iso(), band=band, payload=jsonable(payload)
                )
            )

    def get_fusion(self, patient_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                select(fusion_results).where(fusion_results.c.patient_id == patient_id)
            ).mappings().first()
        return dict(row["payload"]) if row else None

    def _hydrate_fusion(self, conn, rec: PatientRecord) -> None:
        row = conn.execute(
            select(fusion_results).where(fusion_results.c.patient_id == rec.id)
        ).mappings().first()
        if row:
            rec.fusion = dict(row["payload"])


# --------------------------------------------------------------------------- #
# Mapeamento linha → objeto
# --------------------------------------------------------------------------- #
def _to_record(row) -> PatientRecord:
    return PatientRecord(
        id=row["id"],
        name=row["name"],
        age=row["age"],
        sex=row["sex"],
        record_number=row["record_number"],
        reason=row["reason"],
        created_at=from_iso(row["created_at"]),
    )


def _to_run(row) -> AnalysisRun:
    return AnalysisRun(
        id=row["id"],
        modality=row["modality"],
        title=row["title"],
        subtitle=row["subtitle"],
        created_at=from_iso(row["created_at"]),
        source_kind=row["source_kind"],
        demo=bool(row["demo"]),
        engine=row["engine"],
        events=[HealthEvent.model_validate(e) for e in (row["events"] or [])],
        ai_analysis=row["ai_analysis"],
        view=row["view"] or {},
        provenance=row["provenance"] or {},
        _arrays_blob=row["arrays"],
    )
