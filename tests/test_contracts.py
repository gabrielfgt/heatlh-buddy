"""Contratos: todo analisador emite HealthEvent válido no esquema canônico."""

from health_buddy.audio.pipeline import analyze_audio
from health_buddy.prescriptions.rules import analyze_prescriptions
from health_buddy.schemas import HealthEvent, Modality
from health_buddy.synthetic.audio import generate_case
from health_buddy.synthetic.pose import generate_exercise
from health_buddy.synthetic.prescriptions import generate_prescription_history
from health_buddy.video.pipeline import analyze_landmarks


def _assert_valid(events, modality):
    assert events, "esperava ao menos um evento"
    for e in events:
        assert isinstance(e, HealthEvent)
        assert e.modality == modality
        assert e.patient_id
        assert e.source
        assert 0.0 <= e.confidence <= 1.0
        # round-trip serializável
        HealthEvent.model_validate_json(e.model_dump_json())


def test_video_events_are_canonical():
    lm = generate_exercise("squat", n_reps=6, fps=15, rom=40, asymmetry=0.5, tremor=0.01, seed=2)
    res = analyze_landmarks(lm, exercise="squat", patient_id="p")
    _assert_valid(res.events, Modality.VIDEO)


def test_audio_events_are_canonical():
    wav = generate_case("alterada", seed=5)
    res = analyze_audio(wav, sr=16000, patient_id="p", sustained_vowel=generate_case("alterada", seed=6, duration=3.0))
    _assert_valid(res.events, Modality.AUDIO)


def test_prescription_events_are_canonical():
    history = generate_prescription_history("p", anomalous=True)
    events = analyze_prescriptions(history, "p")
    _assert_valid(events, Modality.PRESCRIPTION)
