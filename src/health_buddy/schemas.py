"""Contrato de dados canônico do Health Buddy.

Todos os domínios (vitais, vídeo, áudio, prescrições) emitem `HealthEvent` no
mesmo esquema. É a fronteira única de fusão multimodal e serve de `response_format`
estruturado para o GPT. Modelos Pydantic v2.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


def utcnow() -> datetime:
    """Timestamp tz-aware em UTC (evita `datetime.utcnow()`, deprecado)."""
    return datetime.now(timezone.utc)


class Modality(str, Enum):
    VITAL = "vital"
    VIDEO = "video"
    AUDIO = "audio"
    PRESCRIPTION = "prescription"


class Severity(str, Enum):
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        return {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}[self.value]


class RiskBand(str, Enum):
    """Bandas de risco clínico. Alinhadas ao escalonamento NEWS2."""

    GREEN = "green"
    AMBER = "amber"
    RED = "red"

    @property
    def rank(self) -> int:
        return {"green": 0, "amber": 1, "red": 2}[self.value]


# --------------------------------------------------------------------------- #
# Evento canônico
# --------------------------------------------------------------------------- #
class HealthEvent(BaseModel):
    """Um sinal/desvio detectado por qualquer domínio.

    É o único tipo que atravessa a fronteira entre módulos e cai no event store.
    """

    model_config = ConfigDict(use_enum_values=False)

    patient_id: str
    modality: Modality
    timestamp: datetime
    event_type: str = Field(description="Ex.: 'news2_escalation', 'rom_reduzido', 'jitter_elevado'")
    severity: Severity
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    source: str = Field(description="Módulo/detector que gerou o evento")
    metrics: dict[str, Any] = Field(default_factory=dict)
    explanation: str = ""
    evidence_uri: str | None = None

    @field_validator("timestamp")
    @classmethod
    def _ensure_tz(cls, v: datetime) -> datetime:
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)


# --------------------------------------------------------------------------- #
# Sinais vitais
# --------------------------------------------------------------------------- #
class VitalSample(BaseModel):
    """Uma amostra de sinais vitais para um paciente num instante."""

    patient_id: str
    timestamp: datetime
    hr: float | None = Field(default=None, description="Frequência cardíaca (bpm)")
    spo2: float | None = Field(default=None, description="Saturação de O2 (%)")
    sbp: float | None = Field(default=None, description="PA sistólica (mmHg)")
    dbp: float | None = Field(default=None, description="PA diastólica (mmHg)")
    resp_rate: float | None = Field(default=None, description="Frequência respiratória (irpm)")
    temperature: float | None = Field(default=None, description="Temperatura (°C)")
    consciousness: str | None = Field(default="A", description="AVPU: A/C/V/P/U")
    supplemental_o2: bool = Field(default=False, description="Em suplementação de O2")

    @field_validator("timestamp")
    @classmethod
    def _ensure_tz(cls, v: datetime) -> datetime:
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)


class NEWS2Result(BaseModel):
    """Resultado do escore NEWS2 para uma amostra/janela."""

    total: int
    per_parameter: dict[str, int] = Field(default_factory=dict)
    missing: list[str] = Field(default_factory=list)
    partial: bool = False
    band: RiskBand = RiskBand.GREEN
    response: str = ""
    red_score_param: str | None = Field(
        default=None, description="Parâmetro isolado com score 3 (gatilho de resposta)"
    )


# --------------------------------------------------------------------------- #
# Fusão e triagem
# --------------------------------------------------------------------------- #
class PatientRiskScore(BaseModel):
    """Escore de risco unificado pós-fusão multimodal (late fusion)."""

    patient_id: str
    timestamp: datetime
    score: float = Field(ge=0.0, description="Escore contínuo (0 = normal)")
    band: RiskBand
    contributions: dict[str, float] = Field(
        default_factory=dict, description="Contribuição ponderada por fonte/modalidade"
    )
    triggering_events: list[HealthEvent] = Field(default_factory=list)
    hard_override: str | None = Field(
        default=None, description="Motivo de override forçado (ex.: 'spo2_critico')"
    )
    explanation: str = ""


class TriageDecision(BaseModel):
    """Saída estruturada do GPT: triagem e recomendação (NÃO diagnóstico)."""

    patient_id: str
    band: RiskBand
    priority: int = Field(ge=1, le=5, description="1 = mais urgente")
    summary: str
    recommended_actions: list[str] = Field(default_factory=list)
    citations: list[str] = Field(
        default_factory=list, description="Referências de protocolo (verificáveis no RAG)"
    )
    requires_clinician_review: bool = True


class AlertPayload(BaseModel):
    """Alerta acionável entregue à equipe / dashboard."""

    patient_id: str
    created_at: datetime = Field(default_factory=utcnow)
    band: RiskBand
    risk_score: PatientRiskScore
    triage: TriageDecision | None = None
    requires_clinician_review: bool = True
    status: str = Field(default="open", description="open | acknowledged | resolved")
    latency_ms: float | None = Field(
        default=None, description="Latência ingestão→alerta (prova do 'tempo real')"
    )
