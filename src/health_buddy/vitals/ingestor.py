"""Interface de ingestão para o núcleo de tempo real.

A abstração `Ingestor` é o ponto de extensão para produção: no MVP usamos uma
fila em memória (latência mínima, zero infra); em produção troca-se por Redis
Streams / Azure Event Hubs SEM tocar no motor de scoring.
"""

from __future__ import annotations

import queue
from abc import ABC, abstractmethod
from collections.abc import Iterator

from health_buddy.schemas import VitalSample

_SENTINEL = object()


class Ingestor(ABC):
    @abstractmethod
    def put(self, sample: VitalSample) -> None: ...

    @abstractmethod
    def get(self, timeout: float | None = None) -> VitalSample | None:
        """Retorna a próxima amostra, ou None quando o stream terminou."""

    @abstractmethod
    def close(self) -> None: ...

    def __iter__(self) -> Iterator[VitalSample]:
        while True:
            item = self.get()
            if item is None:
                break
            yield item


class InMemoryQueueIngestor(Ingestor):
    def __init__(self, maxsize: int = 0) -> None:
        self._q: queue.Queue = queue.Queue(maxsize=maxsize)
        self._closed = False

    def put(self, sample: VitalSample) -> None:
        self._q.put(sample)

    def get(self, timeout: float | None = None) -> VitalSample | None:
        item = self._q.get(timeout=timeout)
        if item is _SENTINEL:
            return None
        return item

    def close(self) -> None:
        if not self._closed:
            self._q.put(_SENTINEL)
            self._closed = True

    def qsize(self) -> int:
        return self._q.qsize()
