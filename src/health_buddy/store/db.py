"""Fundação de persistência — um engine, um schema, dois bancos.

SQLAlchemy Core (não ORM) para manter o SQL explícito e auditável, com o mesmo
código rodando em **SQLite** (dev/laptop) e **PostgreSQL** (Container Apps com
múltiplas réplicas). Trocar de um para outro é trocar `DATABASE_URL`.

Timestamps são gravados como **texto ISO-8601 em UTC**: ordena e compara
lexicograficamente nos dois bancos, sem depender de tipo de data nativo nem
perder timezone no SQLite.
"""

from __future__ import annotations

import math
import threading
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Float,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.pool import StaticPool

from health_buddy.config import Settings, get_settings

metadata = MetaData()

# --------------------------------------------------------------------------- #
# Fronteira canônica de fusão: todo domínio grava HealthEvent aqui.
# --------------------------------------------------------------------------- #
health_events = Table(
    "health_events",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("patient_id", String(64), nullable=False),
    Column("modality", String(32), nullable=False),
    Column("ts", String(40), nullable=False),
    Column("event_type", String(64), nullable=False),
    Column("severity", String(16), nullable=False),
    Column("confidence", Float, nullable=False),
    Column("source", String(64), nullable=False),
    Column("metrics", JSON, nullable=False),
    Column("explanation", Text, nullable=False, default=""),
    Column("evidence_uri", Text, nullable=True),
    Index("idx_events_patient_ts", "patient_id", "ts"),
)

audit_log = Table(
    "audit_log",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", String(40), nullable=False),
    Column("patient_id", String(64), nullable=True),
    Column("correlation_id", String(64), nullable=True),
    Column("actor", String(64), nullable=False),
    Column("action", String(64), nullable=False),
    Column("payload", JSON, nullable=False),
    Index("idx_audit_patient_ts", "patient_id", "ts"),
)

# --------------------------------------------------------------------------- #
# Prontuário: paciente → análises → fusão. Substitui o registry em memória.
# --------------------------------------------------------------------------- #
patients = Table(
    "patients",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("name", Text, nullable=False),
    Column("age", Integer, nullable=True),
    Column("sex", String(16), nullable=False, default="—"),
    Column("record_number", String(64), nullable=False, default=""),
    Column("reason", Text, nullable=False, default=""),
    Column("created_at", String(40), nullable=False),
    Column("deleted", Boolean, nullable=False, default=False),
    Index("idx_patients_created", "created_at"),
)

analysis_runs = Table(
    "analysis_runs",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("patient_id", String(64), nullable=False),
    Column("modality", String(16), nullable=False),
    Column("title", Text, nullable=False, default=""),
    Column("subtitle", Text, nullable=False, default=""),
    Column("created_at", String(40), nullable=False),
    Column("source_kind", String(16), nullable=False),
    Column("demo", Boolean, nullable=False, default=False),
    Column("engine", Text, nullable=False, default=""),
    # Proveniência: por componente, de onde saiu o dado (chave da honestidade).
    Column("provenance", JSON, nullable=False, default=dict),
    Column("events", JSON, nullable=False, default=list),
    Column("ai_analysis", Text, nullable=False, default=""),
    # Tudo o que a UI precisa renderizar, já normalizado em JSON.
    Column("view", JSON, nullable=False, default=dict),
    # Arrays NumPy (landmarks/waveform) em .npz comprimido, para a fusão.
    Column("arrays", LargeBinary, nullable=True),
    Index("idx_runs_patient_created", "patient_id", "created_at"),
)

fusion_results = Table(
    "fusion_results",
    metadata,
    Column("patient_id", String(64), primary_key=True),
    Column("created_at", String(40), nullable=False),
    Column("band", String(16), nullable=False),
    Column("payload", JSON, nullable=False),
)

# --------------------------------------------------------------------------- #
# Entrega de alerta. Existe porque "alerta disparado" e "equipe avisada" são
# fatos diferentes: um webhook fora do ar não pode virar silêncio na tela.
# --------------------------------------------------------------------------- #
alert_deliveries = Table(
    "alert_deliveries",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("patient_id", String(64), nullable=False),
    Column("created_at", String(40), nullable=False),
    Column("band", String(16), nullable=False),
    Column("sink", String(64), nullable=False),
    Column("status", String(16), nullable=False),  # delivered | failed
    Column("attempts", Integer, nullable=False, default=1),
    Column("latency_ms", Float, nullable=False, default=0.0),
    Column("error", Text, nullable=False, default=""),
    Index("idx_deliveries_patient_created", "patient_id", "created_at"),
)


# --------------------------------------------------------------------------- #
# Engine
# --------------------------------------------------------------------------- #
_engines: dict[str, Engine] = {}
_lock = threading.Lock()


def make_engine(url: str, *, echo: bool = False, pool_size: int = 5) -> Engine:
    """Cria o engine com os ajustes que cada banco exige.

    SQLite `:memory:` precisa de `StaticPool` — sem isso cada conexão veria um
    banco vazio diferente, e o schema criado na subida desapareceria.
    """
    if url.startswith("sqlite"):
        in_memory = ":memory:" in url
        engine = create_engine(
            url,
            echo=echo,
            future=True,
            connect_args={"check_same_thread": False},
            poolclass=StaticPool if in_memory else None,
        )
        if not in_memory:
            with engine.begin() as conn:
                # WAL: leitores não bloqueiam o escritor (uvicorn usa threadpool).
                conn.execute(text("PRAGMA journal_mode=WAL"))
                conn.execute(text("PRAGMA busy_timeout=5000"))
        return engine
    return create_engine(
        url, echo=echo, future=True, pool_size=pool_size, max_overflow=pool_size, pool_pre_ping=True
    )


def get_engine(settings: Settings | None = None, url: str | None = None) -> Engine:
    """Engine compartilhado por URL, com o schema garantido na primeira vez."""
    s = settings or get_settings()
    resolved = url or s.sqlalchemy_url
    with _lock:
        engine = _engines.get(resolved)
        if engine is None:
            engine = make_engine(resolved, echo=s.db_echo, pool_size=s.db_pool_size)
            metadata.create_all(engine, checkfirst=True)
            _engines[resolved] = engine
        return engine


def dispose_engines() -> None:
    """Fecha e esquece todos os engines.

    Limpar o cache junto é essencial: sem isso, um engine descartado continuaria
    sendo devolvido por `get_engine` com o pool morto. Não é chamado no shutdown
    da webapp — em SQLite `:memory:` o pool *é* o banco, e o processo está
    terminando de qualquer forma.
    """
    with _lock:
        for engine in _engines.values():
            engine.dispose()
        _engines.clear()


def iso(dt: datetime | None = None) -> str:
    """Serializa em ISO-8601 UTC — o formato único de timestamp no banco."""
    dt = dt or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def from_iso(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def jsonable(value):
    """Normaliza para algo que `json.dumps` aceita nas colunas JSON.

    Necessário porque as métricas nascem em NumPy: `round(np.float64(...))` devolve
    `np.float64`, que o driver rejeita. NaN/inf também não são JSON válido e viram
    `None` (a UI já renderiza isso como "—").
    """
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(v) for v in value]
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, str)):
        return value
    if isinstance(value, float):
        return None if not math.isfinite(value) else value  # NaN/inf não são JSON válido
    if isinstance(value, datetime):
        return iso(value)
    # Sondagem de tipo: `.item()`/`.tolist()` são o protocolo do NumPy. Falhar
    # aqui só significa "não era isso" — o `str(value)` no fim é o fallback.
    for probe in ("item", "tolist"):
        method = getattr(value, probe, None)
        if callable(method):
            try:
                return jsonable(method())
            except Exception:  # noqa: BLE001, S112 - tipo não suportado; tenta o próximo
                continue
    return str(value)


def healthcheck(engine: Engine | None = None) -> tuple[bool, str]:
    """`SELECT 1` — usado pela probe de readiness."""
    try:
        eng = engine or get_engine()
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True, "ok"
    except Exception as exc:  # noqa: BLE001 - a probe precisa reportar qualquer falha
        return False, f"{type(exc).__name__}: {exc}"
