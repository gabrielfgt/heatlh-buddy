"""Late fusion: um escore de risco unificado a partir de eventos multimodais.

Por que LATE fusion (e não early/embeddings): é explicável (cada contribuição é
rastreável até um evento e uma modalidade), não exige treino, e permite regras de
hard-override para sinais críticos — tudo o que um contexto clínico exige de um MVP.

O escore combina, para cada evento na janela do paciente:
    contribuição = severity.rank × peso(modalidade) × confiança
Um hard-override (ex.: SpO2 crítica, NEWS2 vermelho) força a banda RED
independentemente do agregado.
"""

from __future__ import annotations

from datetime import datetime

import yaml

from health_buddy.config import CONFIG_DIR
from health_buddy.schemas import HealthEvent, Modality, PatientRiskScore, RiskBand, Severity

_DEFAULT_WEIGHTS = {
    "vital": 1.0,
    "video": 0.6,
    "audio": 0.5,
    "prescription": 0.7,
}
_DEFAULT_THRESHOLDS = {"amber": 2.5, "red": 5.0}
# event_types que, sozinhos, forçam RED
_DEFAULT_HARD_OVERRIDES = ["news2_red", "spo2_critico", "interacao_grave"]


class LateFusion:
    def __init__(
        self,
        weights: dict[str, float] | None = None,
        thresholds: dict[str, float] | None = None,
        hard_overrides: list[str] | None = None,
    ) -> None:
        self.weights = weights or dict(_DEFAULT_WEIGHTS)
        self.thresholds = thresholds or dict(_DEFAULT_THRESHOLDS)
        self.hard_overrides = hard_overrides or list(_DEFAULT_HARD_OVERRIDES)

    @classmethod
    def from_config(cls, path: str | None = None) -> "LateFusion":
        cfg_path = path or (CONFIG_DIR / "fusion_weights.yaml")
        try:
            with open(cfg_path) as fh:
                cfg = yaml.safe_load(fh) or {}
            return cls(
                weights=cfg.get("weights"),
                thresholds=cfg.get("thresholds"),
                hard_overrides=cfg.get("hard_overrides"),
            )
        except FileNotFoundError:
            return cls()

    def score(
        self, patient_id: str, events: list[HealthEvent], timestamp: datetime | None = None
    ) -> PatientRiskScore:
        contributions: dict[str, float] = {}
        override: str | None = None
        triggering: list[HealthEvent] = []

        for e in events:
            modality = e.modality.value if isinstance(e.modality, Modality) else str(e.modality)
            weight = self.weights.get(modality, 0.5)
            sev = e.severity if isinstance(e.severity, Severity) else Severity(e.severity)
            contrib = sev.rank * weight * e.confidence
            contributions[modality] = contributions.get(modality, 0.0) + contrib

            # Hard-override por tipo de evento crítico
            if e.event_type in self.hard_overrides or sev == Severity.CRITICAL:
                override = e.event_type
                triggering.append(e)
            elif contrib > 0:
                triggering.append(e)

        raw = sum(contributions.values())
        band = self._band(raw, override)
        ts = timestamp or (events[-1].timestamp if events else datetime.now())

        return PatientRiskScore(
            patient_id=patient_id,
            timestamp=ts,
            score=round(raw, 3),
            band=band,
            contributions={k: round(v, 3) for k, v in contributions.items()},
            triggering_events=triggering,
            hard_override=override,
            explanation=self._explain(contributions, band, override),
        )

    def _band(self, raw: float, override: str | None) -> RiskBand:
        if override is not None:
            return RiskBand.RED
        if raw >= self.thresholds["red"]:
            return RiskBand.RED
        if raw >= self.thresholds["amber"]:
            return RiskBand.AMBER
        return RiskBand.GREEN

    @staticmethod
    def _explain(contributions: dict[str, float], band: RiskBand, override: str | None) -> str:
        if override:
            return f"Banda {band.value.upper()} por hard-override: {override}."
        if not contributions:
            return "Sem sinais anômalos na janela."
        parts = ", ".join(f"{k}={v:.2f}" for k, v in sorted(contributions.items()))
        return f"Banda {band.value.upper()} por fusão de contribuições ({parts})."
