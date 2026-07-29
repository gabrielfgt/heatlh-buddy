"""Janela deslizante de amostras por paciente."""

from __future__ import annotations

from collections import deque

from health_buddy.schemas import VitalSample


class SlidingWindow:
    """Últimas N amostras de um paciente (deque com maxlen)."""

    def __init__(self, patient_id: str, maxlen: int = 120) -> None:
        self.patient_id = patient_id
        self._samples: deque[VitalSample] = deque(maxlen=maxlen)

    def add(self, sample: VitalSample) -> None:
        self._samples.append(sample)

    @property
    def latest(self) -> VitalSample | None:
        return self._samples[-1] if self._samples else None

    def series(self, signal: str) -> list[float]:
        return [getattr(s, signal) for s in self._samples if getattr(s, signal) is not None]

    def samples(self) -> list[VitalSample]:
        return list(self._samples)

    def __len__(self) -> int:
        return len(self._samples)
