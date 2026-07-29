"""Áudio: extração de biomarcadores e pipeline de análise."""

from health_buddy.audio.acoustic_features import extract_features
from health_buddy.audio.azure_speech import mock_transcript
from health_buddy.audio.pipeline import analyze_audio
from health_buddy.synthetic.audio import generate_case


def test_features_discriminate_normal_vs_altered():
    normal = extract_features(generate_case("normal", seed=3), 16000)
    altered = extract_features(generate_case("alterada", seed=3), 16000)
    assert normal.reliable and altered.reliable
    # voz alterada: mais jitter, menos harmonicidade, mais pausas
    assert altered.jitter_local > normal.jitter_local
    assert altered.hnr_db < normal.hnr_db
    assert altered.n_pauses >= normal.n_pauses


def test_pipeline_emits_events_and_uses_the_given_transcript():
    """A transcrição é SEMPRE fornecida pelo chamador — o pipeline não inventa fala."""
    wav = generate_case("alterada", seed=5)
    vowel = generate_case("alterada", seed=6, pause_ratio=0.0, duration=3.0)
    res = analyze_audio(
        wav, sr=16000, patient_id="p", sustained_vowel=vowel,
        transcript=mock_transcript("altered"),
    )
    assert any(s.speaker == "paciente" for s in res.transcript)
    assert "falta de ar" in res.critical_terms
    assert len(res.events) >= 1
    assert all(e.explanation.endswith("não é diagnóstico)") for e in res.events)
    assert res.nlp_provider  # proveniência do NLP declarada


def test_pipeline_without_transcript_measures_voice_but_invents_no_text():
    """Sem transcrição: biomarcadores reais, zero texto fabricado."""
    wav = generate_case("alterada", seed=5)
    res = analyze_audio(wav, sr=16000, patient_id="p")
    assert res.transcript == []
    assert res.critical_terms == []
    assert res.entities == []
    # Os eventos acústicos continuam saindo: eles vêm da waveform, não do texto.
    assert any(e.source == "audio_biomarkers" for e in res.events)
