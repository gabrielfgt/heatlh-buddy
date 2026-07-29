"""Testes de regressão da regra central: NUNCA fabricar dado clínico.

O defeito original: enviar um `.mp3` (indecodificável sem o extra `[audio]`)
fazia o sistema gerar uma **voz sintética**, medir jitter/shimmer/HNR dela e
exibir os números como biomarcadores do paciente — sem marcar como demonstração.

Estes testes travam o comportamento correto:
- mídia real indecodificável ⇒ erro explícito, com instrução;
- vídeo sem MediaPipe ⇒ erro explícito, nunca sessão sintética;
- transcrição indisponível ⇒ biomarcadores REAIS + aviso, nunca texto inventado;
- exemplo sintético ⇒ permitido, mas sempre `demo=True` e rotulado.
"""

from __future__ import annotations

import io
import struct

import numpy as np
import pytest

from health_buddy.capabilities import report
from health_buddy.errors import MediaAnalysisError
from health_buddy.synthetic.audio import generate_case
from health_buddy.webapp.services import REGISTRY


def _wav_bytes(sr: int = 16000) -> bytes:
    wave = np.clip(generate_case("alterada", seed=7), -1, 1)
    pcm = (wave * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    buf.write(b"RIFF")
    buf.write(struct.pack("<I", 36 + len(pcm)))
    buf.write(b"WAVE")
    buf.write(b"fmt ")
    buf.write(struct.pack("<IHHIIHH", 16, 1, 1, sr, sr * 2, 2, 16))
    buf.write(b"data")
    buf.write(struct.pack("<I", len(pcm)))
    buf.write(pcm)
    return buf.getvalue()


@pytest.fixture()
def patient_id() -> str:
    return REGISTRY.create_patient(name="Sem Fabricação", age=61, sex="M").id


# --------------------------------------------------------------- áudio irreal
def test_undecodable_audio_upload_is_rejected_not_synthesized(patient_id):
    """Um mp3 sem codec instalado deve ERRAR — não virar voz sintética."""
    fake_mp3 = b"ID3\x03\x00\x00\x00" + b"\x00" * 4000
    with pytest.raises(MediaAnalysisError) as exc:
        REGISTRY.analyze_audio(
            patient_id, source_kind="upload", file_bytes=fake_mp3, filename="consulta.mp3"
        )
    # A mensagem tem de dizer o que fazer, senão o operador fica travado.
    assert "WAV" in str(exc.value) or "audio" in str(exc.value)
    # E nada pode ter sido gravado no prontuário.
    assert "audio" not in (REGISTRY.get_patient(patient_id).runs)


def test_empty_audio_upload_is_rejected(patient_id):
    with pytest.raises(MediaAnalysisError):
        REGISTRY.analyze_audio(patient_id, source_kind="upload", file_bytes=None, filename="x.wav")


def test_real_wav_yields_measured_biomarkers_and_transcription_warning(patient_id):
    """WAV real: biomarcadores medidos, `demo=False`, e transcrição ausente AVISADA.

    Na suíte não há provedor de fala (FORCE_MOCK_SERVICES), então o conteúdo
    falado não pode ser transcrito. O correto é entregar o que foi medido de
    verdade e declarar a lacuna — não preencher com transcrição de demonstração.
    """
    run = REGISTRY.analyze_audio(
        patient_id, source_kind="record", file_bytes=_wav_bytes(), filename="consulta.wav"
    )
    assert run.demo is False
    assert run.view["transcript"] == []  # nenhuma fala inventada
    assert run.view["warnings"], "a ausência de transcrição precisa aparecer como aviso"
    assert "medida" in run.provenance["áudio"] or "medido" in run.provenance["áudio"]
    assert run.arrays["waveform"].size > 0  # a waveform gravada é a do arquivo enviado


# --------------------------------------------------------------- vídeo irreal
@pytest.mark.skipif(
    report().is_ok("video_pose"), reason="MediaPipe instalado: o caminho real está disponível"
)
def test_video_upload_without_mediapipe_is_rejected(patient_id, tmp_path):
    """Sem MediaPipe, upload de vídeo ERRA com instrução de instalação."""
    video = tmp_path / "fisio.mp4"
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 5000)
    with pytest.raises(MediaAnalysisError) as exc:
        REGISTRY.analyze_video(
            patient_id, source_kind="upload", video_path=str(video), filename="fisio.mp4"
        )
    assert "video" in str(exc.value)  # cita o extra a instalar
    assert "video" not in REGISTRY.get_patient(patient_id).runs


def test_video_upload_without_file_is_rejected(patient_id):
    with pytest.raises(MediaAnalysisError):
        REGISTRY.analyze_video(patient_id, source_kind="upload", video_path=None)


# ------------------------------------------------------- exemplos sintéticos
def test_synthetic_example_is_allowed_but_always_labelled(patient_id):
    """O exemplo sintético continua existindo — explicitamente marcado."""
    run = REGISTRY.analyze_video(patient_id, source_kind="example", severity="acentuado")
    assert run.demo is True
    assert "SINTÉTICA" in run.provenance["pose"]

    audio = REGISTRY.analyze_audio(patient_id, source_kind="example", scenario="altered")
    assert audio.demo is True
    assert "SINTÉTICA" in audio.provenance["áudio"]

    vitals = REGISTRY.analyze_vitals(patient_id, source_kind="example", scenario="deterioracao")
    assert vitals.demo is True
    assert "SINTÉTICA" in vitals.provenance["amostras"]


def test_examples_can_be_disabled(patient_id, monkeypatch):
    """Com ALLOW_SYNTHETIC_EXAMPLES=false, nem o exemplo passa."""
    monkeypatch.setattr(REGISTRY.settings, "allow_synthetic_examples", False)
    with pytest.raises(MediaAnalysisError):
        REGISTRY.analyze_audio(patient_id, source_kind="example", scenario="altered")


# ----------------------------------------------------------------- CSV real
def test_csv_over_row_limit_errors_instead_of_truncating(patient_id, monkeypatch):
    """Truncar em silêncio faria o painel afirmar cobertura que não teve."""
    monkeypatch.setattr(REGISTRY.settings, "max_csv_rows", 5)
    rows = ["timestamp,hr,spo2"] + [f"2026-01-01 08:{i:02d}:00,80,97" for i in range(20)]
    with pytest.raises(MediaAnalysisError) as exc:
        REGISTRY.analyze_vitals(
            patient_id, source_kind="csv", csv_bytes="\n".join(rows).encode()
        )
    assert "linhas" in str(exc.value)


def test_csv_without_known_columns_errors(patient_id):
    with pytest.raises(MediaAnalysisError) as exc:
        REGISTRY.analyze_vitals(patient_id, source_kind="csv", csv_bytes=b"foo,bar\n1,2")
    assert "coluna" in str(exc.value)
