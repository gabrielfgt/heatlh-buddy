"""Base de conhecimento para RAG sobre protocolos clínicos.

Aterra as recomendações do GPT em fonte VERIFICÁVEL: cada chunk tem um `source` e
o guardrail rejeita qualquer citação que não exista no contexto recuperado.

Offline: recuperação por similaridade de saco-de-palavras (cosseno), determinística
e sem dependências. Com `[rag]` + chave OpenAI, o caminho de produção usa Chroma +
text-embedding-3-small (embeddings semânticos).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from health_buddy.config import get_settings

# Corpus mínimo e curado de protocolos (referências ILUSTRATIVAS para o MVP).
_DEFAULT_CORPUS: list[tuple[str, str]] = [
    (
        "NEWS2-RCP-2017",
        "NEWS2: escore agregado de 5 ou 6 indica resposta urgente com avaliação por "
        "profissional habilitado; escore 7 ou mais indica resposta de emergência com "
        "acionamento do time de resposta rápida. Um único parâmetro pontuando 3 exige "
        "revisão urgente à beira do leito.",
    ),
    (
        "SSC-Sepsis-2021",
        "Suspeita de sepse: qSOFA maior ou igual a 2 dentre frequência respiratória maior "
        "ou igual a 22, pressão sistólica menor ou igual a 100 e alteração do nível de "
        "consciência. Iniciar bundle de sepse: culturas, lactato, antibiótico precoce e "
        "ressuscitação volêmica.",
    ),
    (
        "RespFailure-Guide",
        "Queda de SpO2 associada a aumento da frequência respiratória sugere insuficiência "
        "respiratória. Ofertar oxigênio suplementar titulado ao alvo, reavaliar e considerar "
        "suporte ventilatório conforme evolução.",
    ),
    (
        "Falls-Immobility",
        "Imobilidade prolongada aumenta o risco de úlceras por pressão e tromboembolismo "
        "venoso; mobilização precoce e profilaxia devem ser consideradas. Agitação súbita "
        "pode indicar delirium.",
    ),
    (
        "DrugInteractions-Bull",
        "Anticoagulantes como varfarina associados a anti-inflamatórios/dipirona aumentam o "
        "risco de sangramento; monitorar e revisar a prescrição. Opioides combinados "
        "aumentam o risco de depressão respiratória.",
    ),
]

_TOKEN_RE = re.compile(r"[a-zà-ú0-9]+", re.IGNORECASE)


def _tokenize(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN_RE.findall(text) if len(t) > 2]


@dataclass
class Doc:
    id: str
    source: str
    text: str
    score: float = 0.0


class KnowledgeBase:
    def __init__(self, use_embeddings: bool | None = None) -> None:
        self.settings = get_settings()
        self.use_embeddings = (
            use_embeddings if use_embeddings is not None else self.settings.llm_enabled
        )
        self._docs: list[Doc] = []
        self._vecs: list[dict[str, float]] = []
        self._idf: dict[str, float] = {}

    # ------------------------------------------------------------------- build
    def add_documents(self, docs: list[tuple[str, str]]) -> None:
        for source, text in docs:
            self._docs.append(Doc(id=f"{source}#{len(self._docs)}", source=source, text=text))
        self._reindex()

    def load_default(self) -> "KnowledgeBase":
        self.add_documents(_DEFAULT_CORPUS)
        return self

    def _reindex(self) -> None:
        n = len(self._docs)
        df: dict[str, int] = {}
        toks_all = []
        for d in self._docs:
            toks = set(_tokenize(d.text))
            toks_all.append(toks)
            for t in toks:
                df[t] = df.get(t, 0) + 1
        self._idf = {t: math.log((1 + n) / (1 + c)) + 1.0 for t, c in df.items()}
        self._vecs = []
        for d in self._docs:
            self._vecs.append(self._vectorize(d.text))

    def _vectorize(self, text: str) -> dict[str, float]:
        tf: dict[str, float] = {}
        toks = _tokenize(text)
        for t in toks:
            tf[t] = tf.get(t, 0.0) + 1.0
        vec = {t: (c / len(toks)) * self._idf.get(t, 1.0) for t, c in tf.items()} if toks else {}
        return vec

    @staticmethod
    def _cosine(a: dict[str, float], b: dict[str, float]) -> float:
        if not a or not b:
            return 0.0
        common = set(a) & set(b)
        num = sum(a[t] * b[t] for t in common)
        na = math.sqrt(sum(v * v for v in a.values()))
        nb = math.sqrt(sum(v * v for v in b.values()))
        return num / (na * nb) if na and nb else 0.0

    # ------------------------------------------------------------------ search
    def search(self, query: str, k: int = 3) -> list[Doc]:
        if not self._docs:
            self.load_default()
        qv = self._vectorize(query)
        scored = []
        for d, dv in zip(self._docs, self._vecs):
            s = self._cosine(qv, dv)
            scored.append(Doc(id=d.id, source=d.source, text=d.text, score=round(s, 4)))
        scored.sort(key=lambda d: d.score, reverse=True)
        return [d for d in scored[:k] if d.score > 0] or scored[:1]

    def sources(self) -> set[str]:
        return {d.source for d in self._docs}
