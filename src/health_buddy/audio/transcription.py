"""Resolução do motor de transcrição da consulta.

Ordem de preferência quando `SPEECH_PROVIDER=auto`:

1. **Azure AI Speech** — pt-BR conversacional COM diarização (médico/paciente);
2. **OpenAI Whisper** — transcrição real, SEM diarização nativa;
3. nada — e aí o áudio enviado é **recusado**, não transcrito por mock.

A regra P0: áudio real do paciente nunca é substituído por transcrição
sintética. `allow_mock=True` só é passado pelos fluxos de exemplo, que já estão
rotulados como demonstração na interface.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from health_buddy.audio.azure_speech import (
    AzureSpeechAdapter,
    TranscriptSegment,
    assign_roles,
    mock_transcript,
    patient_text,
)
from health_buddy.config import get_settings
from health_buddy.errors import MediaAnalysisError, ProviderUnavailable

ENGINE_LABEL = {
    "azure": "Azure AI Speech (diarizado)",
    "openai_whisper": "OpenAI Whisper (sem diarização)",
    "mock": "transcrição de demonstração (sintética)",
    # Estado explícito: houve áudio real, mas nenhum motor pôde transcrevê-lo.
    # Continua sendo melhor que preencher com texto inventado.
    "off": "não transcrito — nenhum provedor de fala disponível",
}


@dataclass
class TranscriptionResult:
    segments: list[TranscriptSegment] = field(default_factory=list)
    engine: str = "mock"  # azure | openai_whisper | mock
    diarized: bool = False

    @property
    def full_text(self) -> str:
        return " ".join(s.text for s in self.segments).strip()

    @property
    def analysis_text(self) -> str:
        """Texto para o NLP clínico: fala do paciente se diarizado, senão a consulta."""
        pt = patient_text(self.segments)
        return pt if pt else self.full_text

    @property
    def label(self) -> str:
        return ENGINE_LABEL.get(self.engine, self.engine)


def resolve_engine() -> str:
    """Motor efetivo: `azure`, `openai_whisper` ou `off`."""
    mode = get_settings().speech_mode
    return {"azure": "azure", "whisper": "openai_whisper", "off": "off"}[mode]


def transcribe_consultation(
    audio_path: str | None = None,
    scenario: str = "altered",
    *,
    allow_mock: bool = False,
) -> TranscriptionResult:
    """Transcreve a consulta pelo melhor motor disponível.

    - `audio_path` presente → exige um motor real; erro explícito se não houver.
    - `audio_path` ausente  → só é válido em fluxo de exemplo (`allow_mock=True`).
    """
    if audio_path is None:
        if not allow_mock:
            raise MediaAnalysisError(
                "Nenhum áudio recebido para transcrever.",
                remediation="Grave a consulta ou envie um arquivo de áudio.",
            )
        return TranscriptionResult(segments=mock_transcript(scenario), engine="mock", diarized=True)

    engine = resolve_engine()

    if engine == "off":
        raise MediaAnalysisError(
            "Nenhum serviço de transcrição está configurado, então o áudio enviado não pode ser "
            "transcrito. O sistema não substitui a fala do paciente por texto de demonstração.",
            remediation=(
                "Configure AZURE_SPEECH_KEY + AZURE_SPEECH_REGION (recomendado, com diarização) "
                "ou OPENAI_API_KEY (Whisper, sem diarização)."
            ),
        )

    if engine == "azure":  # pragma: no cover - requer chave/rede
        segments = AzureSpeechAdapter().transcribe(audio_path)
        if not segments:
            raise MediaAnalysisError(
                "O Azure AI Speech não reconheceu fala neste áudio.",
                remediation="Verifique o volume, o idioma e se o arquivo não está silencioso.",
            )
        return TranscriptionResult(segments=segments, engine="azure", diarized=True)

    # Whisper — transcrição real, sem diarização nativa.
    segments = _whisper(audio_path)  # pragma: no cover - requer chave/rede
    if not segments:  # pragma: no cover
        raise MediaAnalysisError(
            "O Whisper não reconheceu fala neste áudio.",
            remediation="Verifique o volume e a duração da gravação.",
        )
    return TranscriptionResult(segments=segments, engine="openai_whisper", diarized=False)


def _whisper(audio_path: str) -> list[TranscriptSegment]:  # pragma: no cover - requer chave/rede
    """Transcreve via OpenAI Whisper (`verbose_json` → segmentos com timestamps)."""
    try:
        from openai import OpenAI
    except ImportError as exc:
        raise ProviderUnavailable(
            "OpenAI Whisper", "pacote openai não instalado", 'pip install "health-buddy[llm]"'
        ) from exc

    s = get_settings()
    client = OpenAI(api_key=s.openai_api_key, timeout=s.llm_timeout_s)
    try:
        with open(audio_path, "rb") as fh:
            resp = client.audio.transcriptions.create(
                model="whisper-1", file=fh, language="pt", response_format="verbose_json"
            )
    except Exception as exc:  # qualquer falha vira erro explícito
        raise ProviderUnavailable(
            "OpenAI Whisper", str(exc), "verifique a chave, a cota e o formato do áudio."
        ) from exc

    segments: list[TranscriptSegment] = []
    for seg in getattr(resp, "segments", None) or []:
        text = (getattr(seg, "text", "") or "").strip()
        if not text:
            continue
        segments.append(
            TranscriptSegment(
                speaker="consulta",
                raw_speaker="whisper",
                text=text,
                start=float(getattr(seg, "start", 0.0) or 0.0),
                end=float(getattr(seg, "end", 0.0) or 0.0),
            )
        )
    if not segments:
        text = (getattr(resp, "text", "") or "").strip()
        if text:
            segments.append(
                TranscriptSegment(speaker="consulta", raw_speaker="whisper", text=text, start=0.0, end=0.0)
            )
    return segments


__all__ = [
    "ENGINE_LABEL",
    "TranscriptionResult",
    "assign_roles",
    "resolve_engine",
    "transcribe_consultation",
]
