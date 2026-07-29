"""Resolução de transcrição + narrativas por modalidade (offline)."""

import numpy as np
import pytest

from health_buddy.audio.decode import decode_wav_bytes, is_wav
from health_buddy.audio.transcription import resolve_engine, transcribe_consultation
from health_buddy.errors import MediaAnalysisError
from health_buddy.llm import analysis as narrate


def test_engine_resolves_to_off_when_no_provider_is_configured():
    # conftest força FORCE_MOCK_SERVICES=true → nenhum provedor ativo.
    # "off" e não "mock": sem provedor, não existe transcrição — e isso tem de
    # aparecer como ausência, não como texto de demonstração.
    assert resolve_engine() == "off"


def test_real_audio_without_provider_raises_with_remediation(tmp_path):
    audio = tmp_path / "consulta.wav"
    audio.write_bytes(b"RIFF" + b"\x00" * 40)
    with pytest.raises(MediaAnalysisError) as exc:
        transcribe_consultation(audio_path=str(audio))
    msg = str(exc.value)
    assert "AZURE_SPEECH_KEY" in msg and "OPENAI_API_KEY" in msg


def test_mock_transcript_requires_explicit_opt_in():
    """Sem áudio E sem `allow_mock`, transcrever é erro — não silêncio nem mock."""
    with pytest.raises(MediaAnalysisError):
        transcribe_consultation(audio_path=None)

    res = transcribe_consultation(audio_path=None, scenario="altered", allow_mock=True)
    assert res.engine == "mock" and res.diarized
    assert {"medico", "paciente"} <= {s.speaker for s in res.segments}
    assert res.analysis_text  # fala do paciente não vazia
    assert "sintética" in res.label  # o rótulo diz o que é


def test_wav_roundtrip_decodes():
    import io
    import struct

    sr = 16000
    wave = (np.sin(np.linspace(0, 2 * np.pi * 5, sr)) * 0.5)
    pcm = (wave * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    buf.write(b"RIFF"); buf.write(struct.pack("<I", 36 + len(pcm))); buf.write(b"WAVE")
    buf.write(b"fmt "); buf.write(struct.pack("<IHHIIHH", 16, 1, 1, sr, sr * 2, 2, 16))
    buf.write(b"data"); buf.write(struct.pack("<I", len(pcm))); buf.write(pcm)
    data = buf.getvalue()
    assert is_wav(data)
    wav, out_sr = decode_wav_bytes(data)
    assert out_sr == sr and wav.dtype == np.float32 and wav.size == sr


def test_vitals_narrative_fallback_has_disclaimer():
    md = narrate.vitals_analysis(peak_news2=8, current_news2=6, events=[], latency_ms=1.2,
                                 n_samples=120, n_alerts=3)
    assert "não é diagnóstico" in md and "NEWS2 de pico" in md
