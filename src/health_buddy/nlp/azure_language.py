"""Adapter Azure AI Language — Text Analytics for Health (TA4H) + sentimento.

Extrai entidades clínicas (sintomas, medicações, doses) do texto **real** da
consulta. Sem o serviço configurado, cai num **léxico local pt-BR**.

Essa degradação é legítima e diferente de fabricar dado: o léxico processa a
mesma transcrição real, só com recall menor. A proveniência devolvida por
`provider_label()` diz qual caminho produziu o resultado, e a UI exibe isso.

Limitação do serviço: TA4H em `pt` é **PREVIEW** (só inglês é GA) — daí a
estratégia híbrida (TA4H + extração via LLM) documentada no relatório técnico.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from health_buddy.config import get_settings
from health_buddy.errors import ProviderUnavailable

# Léxico mínimo pt-BR do caminho degradado (proxy do TA4H).
_SYMPTOMS = [
    "falta de ar", "cansaço", "cansado", "fadiga", "tosse", "febre", "dor",
    "tontura", "tonto", "dispneia", "náusea", "palpitação",
]
_MEDICATIONS = [
    "dipirona", "amoxicilina", "losartana", "metformina", "omeprazol",
    "captopril", "furosemida", "insulina", "morfina", "tramadol", "varfarina",
]
_CRITICAL_TERMS = ["falta de ar", "dispneia", "dor no peito", "palpitação", "confusão"]
_NEGATIVE_CUES = ["cansado", "falta de ar", "dor", "tonto", "não passa"]

_DOSAGE_RE = re.compile(r"\b(\d+)\s?(mg|ml|g|comprimidos?|mcg)\b")


@dataclass
class ClinicalEntity:
    text: str
    category: str  # Symptom | Medication | Dosage | ...
    confidence: float = 0.8

    def as_dict(self) -> dict:
        return {"text": self.text, "category": self.category, "confidence": self.confidence}


class AzureLanguageAdapter:
    def __init__(self) -> None:
        self.settings = get_settings()

    @property
    def enabled(self) -> bool:
        return self.settings.language_mode == "azure"

    def provider_label(self) -> str:
        return (
            f"Azure AI Language · TA4H ({self.settings.azure_language_code}, preview)"
            if self.enabled
            else "léxico clínico local pt-BR (recall reduzido)"
        )

    # ------------------------------------------------------------------ público
    def extract_entities(self, text: str) -> list[ClinicalEntity]:
        if not text.strip():
            return []
        if self.enabled:
            return self._azure_entities(text)  # pragma: no cover - rede
        return self._lexicon_entities(text)

    def critical_terms(self, text: str) -> list[str]:
        low = text.lower()
        return [t for t in _CRITICAL_TERMS if t in low]

    def sentiment(self, text: str) -> str:
        if not text.strip():
            return "neutral"
        if self.enabled:
            return self._azure_sentiment(text)  # pragma: no cover - rede
        low = text.lower()
        return "negative" if sum(cue in low for cue in _NEGATIVE_CUES) >= 2 else "neutral"

    # ------------------------------------------------------------------ léxico
    def _lexicon_entities(self, text: str) -> list[ClinicalEntity]:
        low = text.lower()
        ents: list[ClinicalEntity] = []
        ents += [ClinicalEntity(s, "Symptom", 0.75) for s in _SYMPTOMS if s in low]
        ents += [ClinicalEntity(m, "Medication", 0.85) for m in _MEDICATIONS if m in low]
        ents += [ClinicalEntity(m.group(0), "Dosage", 0.7) for m in _DOSAGE_RE.finditer(low)]
        seen: set[tuple[str, str]] = set()
        out: list[ClinicalEntity] = []
        for e in ents:
            key = (e.text, e.category)
            if key not in seen:
                seen.add(key)
                out.append(e)
        return out

    # ------------------------------------------------------------------- azure
    def _client(self):  # pragma: no cover - rede
        try:
            from azure.ai.textanalytics import TextAnalyticsClient
        except ImportError as exc:
            raise ProviderUnavailable(
                "Azure AI Language",
                "SDK azure-ai-textanalytics não instalado",
                'instale com: pip install "health-buddy[azure]"',
            ) from exc
        return TextAnalyticsClient(
            endpoint=self.settings.azure_language_endpoint, credential=self._credential()
        )

    def _credential(self):  # pragma: no cover - rede
        if self.settings.azure_use_managed_identity:
            try:
                from azure.identity import DefaultAzureCredential
            except ImportError as exc:
                raise ProviderUnavailable(
                    "Azure AI Language (Managed Identity)",
                    "azure-identity não instalado",
                    'instale com: pip install "health-buddy[azure]"',
                ) from exc
            return DefaultAzureCredential()
        from azure.core.credentials import AzureKeyCredential

        return AzureKeyCredential(self.settings.azure_language_key)

    def _azure_entities(self, text: str) -> list[ClinicalEntity]:  # pragma: no cover - rede
        poller = self._client().begin_analyze_healthcare_entities(
            [text], language=self.settings.azure_language_code
        )
        ents: list[ClinicalEntity] = []
        for doc in poller.result():
            if doc.is_error:
                raise ProviderUnavailable(
                    "Azure AI Language",
                    f"erro do serviço: {getattr(doc.error, 'message', doc.error)}",
                    "verifique endpoint, chave e se TA4H está habilitado na região.",
                )
            ents += [
                ClinicalEntity(text=e.text, category=e.category, confidence=e.confidence_score)
                for e in doc.entities
            ]
        return ents

    def _azure_sentiment(self, text: str) -> str:  # pragma: no cover - rede
        res = self._client().analyze_sentiment([text], language=self.settings.azure_language_code)[0]
        if res.is_error:
            raise ProviderUnavailable(
                "Azure AI Language",
                f"erro de sentimento: {getattr(res.error, 'message', res.error)}",
                "verifique endpoint e chave.",
            )
        return res.sentiment
