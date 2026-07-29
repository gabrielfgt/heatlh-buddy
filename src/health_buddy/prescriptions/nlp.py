"""Extração de prescrição a partir de texto livre (TA4H ou léxico local).

O ponto sensível aqui não é o parsing: é o que acontece com o que **não** foi
entendido. Um extrator que ignora em silêncio 4 de 5 linhas devolve "nenhuma
anomalia" e a tela lê como "prescrição segura". Por isso `ParsedPrescriptions`
carrega `unparsed` e `notes`, e a análise os exibe: ausência de achado numa linha
que não foi lida não é ausência de risco.

A ordem das linhas é a ordem temporal (o requisito é "evolução de prescrições").
Um prefixo de data — `2026-07-01 furosemida 40mg 1x/dia` — é reconhecido e usado
para ordenar; sem data, vale a ordem em que o texto foi escrito.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from health_buddy.nlp.azure_language import AzureLanguageAdapter
from health_buddy.prescriptions.rules import Prescription, known_drugs

_DOSE_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s?(mg|g|mcg|ml)\b", re.IGNORECASE)
_FREQ_RE = re.compile(r"(\d+\s?x\s?/\s?dia|\d+\s?/\s?\d+\s?h)", re.IGNORECASE)
_DATE_RE = re.compile(r"^\s*(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})\s*[-–—;,:]?\s*")
_UNIT_MG = {"mg": 1.0, "g": 1000.0, "mcg": 0.001}


@dataclass
class ParsedPrescriptions:
    """Resultado da extração, com o que ficou de fora explícito."""

    items: list[Prescription] = field(default_factory=list)
    #: Linhas com conteúdo que o extrator não reconheceu como prescrição.
    unparsed: list[str] = field(default_factory=list)
    #: Linhas reconhecidas parcialmente (ex.: volume em mL sem concentração).
    notes: list[str] = field(default_factory=list)
    nlp_label: str = ""

    @property
    def total_lines(self) -> int:
        return len(self.items) + len(self.unparsed)


def _parse_date(raw: str) -> datetime | None:
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _normalize_freq(raw: str | None) -> str:
    """Volta ao vocabulário que `Prescription.daily_mg` entende."""
    if not raw:
        return "1x/dia"
    compact = re.sub(r"\s+", "", raw.lower())
    return compact.replace("x/dia", "x/dia")


def parse_prescription_history(
    text: str, patient_id: str, *, default_timestamp: datetime | None = None
) -> ParsedPrescriptions:
    """Extrai a linha do tempo de prescrições de um texto colado ou de arquivo."""
    base_ts = default_timestamp or datetime.now(timezone.utc)
    lang = AzureLanguageAdapter()
    out = ParsedPrescriptions(nlp_label=lang.provider_label())

    # Vocabulário: o que o NLP achou no texto real + o que o motor de regras conhece.
    # Sem a segunda metade, um fármaco com teto definido em `rules` mas fora do
    # léxico ficaria invisível justamente para a regra que existe para ele.
    entities = lang.extract_entities(text)
    vocabulary = {e.text.lower() for e in entities if e.category.lower().startswith("medicat")}
    vocabulary |= known_drugs()

    dated: list[tuple[int, Prescription]] = []
    for order, line in enumerate(text.splitlines()):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        ts, rest = base_ts, stripped
        if (m := _DATE_RE.match(stripped)) and (parsed := _parse_date(m.group(1))):
            ts, rest = parsed, stripped[m.end():]

        low = rest.lower()
        drug = next((d for d in sorted(vocabulary, key=len, reverse=True) if d in low), None)
        if not drug:
            out.unparsed.append(stripped)
            continue

        dose_mg = 0.0
        if dose := _DOSE_RE.search(rest):
            value = float(dose.group(1).replace(",", "."))
            unit = dose.group(2).lower()
            if unit in _UNIT_MG:
                dose_mg = value * _UNIT_MG[unit]
            else:  # mL sem concentração não converte para massa — não se inventa o valor.
                out.notes.append(
                    f"'{stripped}': dose em mL sem concentração — regras de dose não se aplicam "
                    "a esta linha (o fármaco segue contando para duplicidade e interação)."
                )
        else:
            out.notes.append(f"'{stripped}': fármaco reconhecido sem dose legível.")

        freq_match = _FREQ_RE.search(low)
        dated.append(
            (
                order,
                Prescription(
                    patient_id=patient_id,
                    drug=drug,
                    dose_mg=dose_mg,
                    frequency=_normalize_freq(freq_match.group(1) if freq_match else None),
                    timestamp=ts,
                    raw_text=stripped,
                ),
            )
        )

    # Ordem cronológica; empate resolve pela ordem do texto (estável e previsível).
    dated.sort(key=lambda pair: (pair[1].timestamp or base_ts, pair[0]))
    out.items = [rx for _, rx in dated]
    return out
