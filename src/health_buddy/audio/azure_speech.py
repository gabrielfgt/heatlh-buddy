"""Adapter Azure AI Speech — Speech-to-Text pt-BR com diarização.

Este módulo NÃO tem modo mock silencioso. Se o Azure Speech não está configurado
ou o SDK não está instalado, ele levanta `ProviderUnavailable` com a instrução de
correção. Transcrição de demonstração existe em `mock_transcript()`, que só é
chamada nos fluxos declaradamente sintéticos (botão "analisar exemplo").

Limitação conhecida do serviço: a diarização funde falantes em fala sobreposta e
atribui `Guest-N` em ordem arbitrária. Por isso há uma etapa explícita de
atribuição de papel (médico/paciente), falível e corrigível pelo clínico. Os
biomarcadores devem rodar SÓ no canal do paciente — capture com microfones
separados quando possível.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from health_buddy.config import get_settings
from health_buddy.errors import ProviderUnavailable

_TRANSCRIBE_TIMEOUT_S = 300.0

_MOCK_TRANSCRIPT_ALTERED = [
    ("medico", "Bom dia, como o senhor está se sentindo hoje?", 0.0, 3.2),
    ("paciente", "Estou muito cansado, doutor... sinto falta de ar quando ando.", 3.5, 8.9),
    ("medico", "Desde quando esses sintomas começaram?", 9.2, 11.8),
    ("paciente", "Faz uns três dias... e essa tosse seca não passa de jeito nenhum.", 12.1, 17.6),
    ("medico", "Vou ajustar sua medicação e solicitar alguns exames.", 18.0, 21.4),
    ("paciente", "Tá bom... obrigado. Só tô um pouco tonto também.", 21.8, 25.9),
]

_MOCK_TRANSCRIPT_NORMAL = [
    ("medico", "Bom dia, como a senhora está se sentindo hoje?", 0.0, 3.0),
    ("paciente", "Estou bem melhor, doutor. Dormi bem e não senti dores.", 3.3, 8.0),
    ("medico", "Que ótimo. Está conseguindo se alimentar normalmente?", 8.3, 11.5),
    ("paciente", "Sim, o apetite voltou. Só quero saber quando recebo alta.", 11.8, 16.9),
    ("medico", "Vamos manter a medicação e reavaliar amanhã.", 17.2, 20.4),
    ("paciente", "Perfeito, muito obrigada.", 20.7, 22.5),
]


@dataclass
class TranscriptSegment:
    speaker: str  # papel atribuído: medico | paciente | consulta | desconhecido
    raw_speaker: str  # rótulo cru do serviço (ex.: Guest-1)
    text: str
    start: float
    end: float

    def as_dict(self) -> dict:
        return {
            "speaker": self.speaker,
            "raw_speaker": self.raw_speaker,
            "text": self.text,
            "start": self.start,
            "end": self.end,
        }

    @classmethod
    def from_dict(cls, d: dict) -> TranscriptSegment:
        return cls(
            speaker=d.get("speaker", "desconhecido"),
            raw_speaker=d.get("raw_speaker", ""),
            text=d.get("text", ""),
            start=float(d.get("start", 0.0)),
            end=float(d.get("end", 0.0)),
        )


def mock_transcript(scenario: str = "altered") -> list[TranscriptSegment]:
    """Transcrição SINTÉTICA rotulada — apenas para os fluxos de exemplo."""
    source = _MOCK_TRANSCRIPT_NORMAL if scenario == "normal" else _MOCK_TRANSCRIPT_ALTERED
    return [
        TranscriptSegment(
            speaker=role,
            raw_speaker=f"Guest-{1 if role == 'medico' else 2}",
            text=text,
            start=start,
            end=end,
        )
        for role, text, start, end in source
    ]


class AzureSpeechAdapter:
    """Transcrição conversacional real via Azure AI Speech. Sem fallback oculto."""

    def __init__(self, patient_speaker_hint: str = "paciente") -> None:
        self.settings = get_settings()
        self.patient_speaker_hint = patient_speaker_hint

    @property
    def enabled(self) -> bool:
        return self.settings.speech_mode == "azure"

    def transcribe(self, audio_path: str) -> list[TranscriptSegment]:
        if not self.enabled:
            raise ProviderUnavailable(
                "Azure AI Speech",
                "não configurado",
                "Defina AZURE_SPEECH_KEY e AZURE_SPEECH_REGION.",
            )
        return self._azure(audio_path)

    def _azure(self, audio_path: str) -> list[TranscriptSegment]:  # pragma: no cover - rede
        try:
            import azure.cognitiveservices.speech as speechsdk
        except ImportError as exc:
            raise ProviderUnavailable(
                "Azure AI Speech",
                "SDK azure-cognitiveservices-speech não instalado",
                'instale com: pip install "health-buddy[azure]"',
            ) from exc

        s = self.settings
        if s.azure_speech_endpoint:
            cfg = speechsdk.SpeechConfig(subscription=s.azure_speech_key, endpoint=s.azure_speech_endpoint)
        else:
            cfg = speechsdk.SpeechConfig(subscription=s.azure_speech_key, region=s.azure_speech_region)
        cfg.speech_recognition_language = s.azure_speech_language

        audio_cfg = speechsdk.audio.AudioConfig(filename=audio_path)
        transcriber = speechsdk.transcription.ConversationTranscriber(cfg, audio_cfg)

        segments: list[TranscriptSegment] = []
        done = False
        failure: str | None = None

        def on_transcribed(evt):
            r = evt.result
            if r.text:
                segments.append(
                    TranscriptSegment(
                        speaker="desconhecido",
                        raw_speaker=r.speaker_id or "unknown",
                        text=r.text,
                        start=r.offset / 1e7,
                        end=(r.offset + r.duration) / 1e7,
                    )
                )

        def on_stop(evt):
            nonlocal done
            done = True

        def on_canceled(evt):
            # Cancelamento por erro (auth, formato, cota) NÃO pode virar silêncio.
            nonlocal done, failure
            details = getattr(evt, "error_details", None) or getattr(evt, "reason", "")
            if details and "EndOfStream" not in str(details):
                failure = str(details)
            done = True

        transcriber.transcribed.connect(on_transcribed)
        transcriber.session_stopped.connect(on_stop)
        transcriber.canceled.connect(on_canceled)
        transcriber.start_transcribing_async().get()
        deadline = time.monotonic() + _TRANSCRIBE_TIMEOUT_S
        while not done:
            if time.monotonic() > deadline:
                transcriber.stop_transcribing_async().get()
                raise ProviderUnavailable(
                    "Azure AI Speech",
                    f"tempo excedido ({_TRANSCRIBE_TIMEOUT_S:.0f}s) na transcrição",
                    "divida o áudio em trechos menores.",
                )
            time.sleep(0.2)
        transcriber.stop_transcribing_async().get()

        if failure:
            raise ProviderUnavailable(
                "Azure AI Speech", failure, "verifique chave, região e o formato do áudio."
            )
        return assign_roles(segments, self.patient_speaker_hint)


def assign_roles(
    segments: list[TranscriptSegment], patient_hint: str = "paciente"
) -> list[TranscriptSegment]:
    """Mapeia rótulos crus (`Guest-N`) → papel clínico. Heurística falível.

    Assume que o paciente fala mais (mais palavras). O Azure atribui `Guest-N` em
    ordem arbitrária, então esta etapa é obrigatória — e revisável pelo clínico.
    """
    if not segments:
        return segments
    words: dict[str, int] = {}
    for s in segments:
        words[s.raw_speaker] = words.get(s.raw_speaker, 0) + len(s.text.split())
    if not words:
        return segments
    patient_raw = max(words, key=lambda k: words[k])
    for s in segments:
        if s.speaker in {"medico", "paciente"}:
            continue  # já rotulado
        s.speaker = "paciente" if s.raw_speaker == patient_raw else "medico"
    return segments


def patient_text(segments: list[TranscriptSegment]) -> str:
    return " ".join(s.text for s in segments if s.speaker == "paciente")
