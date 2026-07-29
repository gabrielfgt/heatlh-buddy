"""NEWS2 — National Early Warning Score 2 (RCP UK).

Motor de regras determinístico e explicável por parâmetro. É o coração do núcleo
de tempo real: clinicamente validado, com escalonamento definido, e cada alerta
carrega o breakdown de quanto cada parâmetro pontuou.

Suporta NEWS2 PARCIAL: quando um parâmetro falta (comum no eICU, que não traz
temperatura/consciência por amostra), ele é omitido do total e listado em
`missing`, com `partial=True`. Isso degrada graciosamente em vez de assumir
valores (que subestimariam o risco).

Implementa a SpO2 Scale 1 (padrão). A Scale 2 (insuficiência respiratória
hipercápnica) é um refinamento pós-MVP.
"""

from __future__ import annotations

from health_buddy.config import get_settings
from health_buddy.schemas import NEWS2Result, RiskBand, VitalSample


def _score_resp_rate(v: float) -> int:
    if v <= 8:
        return 3
    if v <= 11:
        return 1
    if v <= 20:
        return 0
    if v <= 24:
        return 2
    return 3


def _score_spo2_scale1(v: float) -> int:
    if v <= 91:
        return 3
    if v <= 93:
        return 2
    if v <= 95:
        return 1
    return 0


def _score_air_or_oxygen(supplemental_o2: bool) -> int:
    return 2 if supplemental_o2 else 0


def _score_sbp(v: float) -> int:
    if v <= 90:
        return 3
    if v <= 100:
        return 2
    if v <= 110:
        return 1
    if v <= 219:
        return 0
    return 3


def _score_pulse(v: float) -> int:
    if v <= 40:
        return 3
    if v <= 50:
        return 1
    if v <= 90:
        return 0
    if v <= 110:
        return 1
    if v <= 130:
        return 2
    return 3


def _score_consciousness(avpu: str) -> int:
    # ACVPU: Alert → 0; qualquer outro (Confusion, Voice, Pain, Unresponsive) → 3
    return 0 if avpu.strip().upper() in {"A", "ALERT"} else 3


def _score_temperature(v: float) -> int:
    if v <= 35.0:
        return 3
    if v <= 36.0:
        return 1
    if v <= 38.0:
        return 0
    if v <= 39.0:
        return 1
    return 2


class NEWS2Engine:
    """Calcula o escore NEWS2 e a banda de risco a partir de uma `VitalSample`."""

    def __init__(self, amber_threshold: int | None = None, red_threshold: int | None = None) -> None:
        s = get_settings()
        self.amber_threshold = amber_threshold if amber_threshold is not None else s.news2_amber_threshold
        self.red_threshold = red_threshold if red_threshold is not None else s.news2_red_threshold

    def score(self, sample: VitalSample) -> NEWS2Result:
        per: dict[str, int] = {}
        missing: list[str] = []

        if sample.resp_rate is not None:
            per["resp_rate"] = _score_resp_rate(sample.resp_rate)
        else:
            missing.append("resp_rate")

        if sample.spo2 is not None:
            per["spo2"] = _score_spo2_scale1(sample.spo2)
        else:
            missing.append("spo2")

        # "Air or oxygen" só é pontuável se soubermos se há suplementação
        per["air_or_oxygen"] = _score_air_or_oxygen(sample.supplemental_o2)

        if sample.sbp is not None:
            per["sbp"] = _score_sbp(sample.sbp)
        else:
            missing.append("sbp")

        if sample.hr is not None:
            per["pulse"] = _score_pulse(sample.hr)
        else:
            missing.append("pulse")

        if sample.consciousness is not None:
            per["consciousness"] = _score_consciousness(sample.consciousness)
        else:
            missing.append("consciousness")

        if sample.temperature is not None:
            per["temperature"] = _score_temperature(sample.temperature)
        else:
            missing.append("temperature")

        total = sum(per.values())
        partial = len(missing) > 0
        red_param = next((k for k, sc in per.items() if sc == 3), None)
        band, response = self._escalate(total, red_param)

        return NEWS2Result(
            total=total,
            per_parameter=per,
            missing=missing,
            partial=partial,
            band=band,
            response=response,
            red_score_param=red_param,
        )

    def _escalate(self, total: int, red_param: str | None) -> tuple[RiskBand, str]:
        if total >= self.red_threshold:
            return RiskBand.RED, "resposta de emergência — acionar time de resposta rápida"
        if total >= self.amber_threshold:
            return RiskBand.AMBER, "resposta urgente — revisão médica imediata"
        if red_param is not None:
            return RiskBand.AMBER, f"revisão urgente — escore isolado 3 em '{red_param}'"
        if total >= 1:
            return RiskBand.GREEN, "monitoramento — resposta de rotina no leito"
        return RiskBand.GREEN, "monitoramento de rotina"
