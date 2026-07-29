"""Detecção estatística robusta do baseline INDIVIDUAL de cada paciente.

Complementa o NEWS2 (que usa limiares populacionais): captura desvios do baseline
próprio do paciente — ex.: HR subindo de 60 para 95, ainda "normal" no NEWS2 mas
anômalo para aquele indivíduo.

Técnicas incrementais, sem treino:
- z-score robusto via mediana / MAD (resistente a outliers, ao contrário de média/desvio);
- EWMA para tendência;
- filtro de Hampel para spikes isolados.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

from health_buddy.schemas import VitalSample

# 0.6745 = Φ⁻¹(0.75): escala o MAD para ser um estimador consistente do desvio
# padrão sob normalidade.
_MAD_SCALE = 0.6745


@dataclass
class BaselineReading:
    signal: str
    value: float
    median: float
    mad: float
    robust_z: float
    ewma: float
    is_anomaly: bool
    is_spike: bool
    n: int


class RobustBaseline:
    """Baseline online de UM sinal (ex.: hr) para UM paciente."""

    def __init__(
        self,
        window: int = 60,
        z_threshold: float = 3.5,
        min_samples: int = 10,
        hampel_k: float = 3.0,
        ewma_alpha: float = 0.3,
    ) -> None:
        self.window = window
        self.z_threshold = z_threshold
        self.min_samples = min_samples
        self.hampel_k = hampel_k
        self.ewma_alpha = ewma_alpha
        self._buf: deque[float] = deque(maxlen=window)
        self._ewma: float | None = None

    @staticmethod
    def _median(xs: list[float]) -> float:
        n = len(xs)
        s = sorted(xs)
        mid = n // 2
        return s[mid] if n % 2 else (s[mid - 1] + s[mid]) / 2.0

    def update(self, signal: str, value: float) -> BaselineReading:
        prior = list(self._buf)  # baseline ANTES de incluir o valor atual
        n = len(prior)

        if n >= self.min_samples:
            med = self._median(prior)
            mad = self._median([abs(x - med) for x in prior])
            scale = mad / _MAD_SCALE if mad > 1e-9 else (self._std(prior) or 1e-9)
            robust_z = (value - med) / scale
            is_anomaly = abs(robust_z) >= self.z_threshold
            is_spike = abs(value - med) > self.hampel_k * (mad / _MAD_SCALE if mad > 1e-9 else 1e-9)
        else:
            med = self._median(prior) if prior else value
            mad = 0.0
            robust_z = 0.0
            is_anomaly = False
            is_spike = False

        # EWMA (tendência) — atualiza sempre
        if self._ewma is None:
            self._ewma = value
        else:
            self._ewma = self.ewma_alpha * value + (1 - self.ewma_alpha) * self._ewma

        self._buf.append(value)
        return BaselineReading(
            signal=signal,
            value=value,
            median=med,
            mad=mad,
            robust_z=robust_z,
            ewma=self._ewma,
            is_anomaly=is_anomaly,
            is_spike=is_spike,
            n=n,
        )

    @staticmethod
    def _std(xs: list[float]) -> float:
        if len(xs) < 2:
            return 0.0
        m = sum(xs) / len(xs)
        return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


class PatientBaselines:
    """Mantém um `RobustBaseline` por sinal, alimentado por `VitalSample`."""

    SIGNALS = ("hr", "spo2", "sbp", "dbp", "resp_rate", "temperature")

    def __init__(self, **kwargs: object) -> None:
        self._baselines: dict[str, RobustBaseline] = {}
        self._kwargs = kwargs

    def update(self, sample: VitalSample) -> dict[str, BaselineReading]:
        readings: dict[str, BaselineReading] = {}
        for sig in self.SIGNALS:
            val = getattr(sample, sig)
            if val is None:
                continue
            bl = self._baselines.get(sig)
            if bl is None:
                bl = RobustBaseline(**self._kwargs)  # type: ignore[arg-type]
                self._baselines[sig] = bl
            readings[sig] = bl.update(sig, float(val))
        return readings
