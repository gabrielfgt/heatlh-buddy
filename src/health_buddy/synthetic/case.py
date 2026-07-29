"""Monta um 'patient case bundle' multimodal ALINHADO (mesmo patient_id).

Nenhum dataset público traz as três modalidades para o mesmo paciente. Este bundle
sintético amarra vitais + vídeo + áudio + prescrição ao mesmo paciente para
demonstrar a MECÂNICA de fusão — prova de conceito, não validação clínica.

As seeds e baselines derivam do patient_id (crc32), então cada paciente tem curvas
distintas e reproduzíveis — o painel parece um sistema real com pacientes diferentes.
"""

from __future__ import annotations

import zlib

from health_buddy.audio.azure_speech import mock_transcript
from health_buddy.synthetic.audio import generate_case as generate_voice
from health_buddy.synthetic.pose import generate_exercise
from health_buddy.synthetic.prescriptions import generate_prescription_history
from health_buddy.synthetic.vitals import generate_patient_vitals


def _seed(patient_id: str, salt: str) -> int:
    return zlib.crc32(f"{patient_id}:{salt}".encode()) % 100_000


def build_case_bundle(patient_id: str = "UTI-001", deteriorating: bool = True) -> dict:
    n = 120
    # baseline individual levemente variado por paciente
    jitter_hr = (_seed(patient_id, "hr") % 14) - 6      # -6..+7 bpm
    jitter_spo2 = (_seed(patient_id, "spo2") % 3)        # 0..2
    baseline = {"hr": 72.0 + jitter_hr, "spo2": 98.0 - jitter_spo2}

    onset = int(n * (0.50 + (_seed(patient_id, "onset") % 20) / 100.0))  # 50%..69%
    vitals = generate_patient_vitals(
        patient_id, n=n, deteriorate_from=onset if deteriorating else None,
        seed=_seed(patient_id, "vitals"), baseline=baseline,
    )

    landmarks = generate_exercise(
        "squat", n_reps=6, fps=15,
        rom=40.0 + (_seed(patient_id, "rom") % 10) if deteriorating else 88.0,
        asymmetry=0.45 if deteriorating else 0.03,
        tremor=0.006 if deteriorating else 0.0,
        seed=_seed(patient_id, "pose"),
    )

    preset = "alterada" if deteriorating else "normal"
    scenario = "altered" if deteriorating else "normal"
    waveform = generate_voice(preset, seed=_seed(patient_id, "voice"))
    vowel = generate_voice(preset, seed=_seed(patient_id, "vowel"), pause_ratio=0.0, duration=3.0)
    prescriptions = generate_prescription_history(patient_id, anomalous=deteriorating)

    return {
        "patient_id": patient_id,
        "vitals": vitals,
        "video_landmarks": landmarks,
        "video_exercise": "squat",
        "audio": {
            "waveform": waveform, "sr": 16000, "sustained_vowel": vowel,
            "scenario": scenario,
            # Bundle 100% sintético: a transcrição de demonstração é declarada aqui,
            # e não improvisada dentro do pipeline de análise.
            "transcript": mock_transcript(scenario),
        },
        "prescriptions": prescriptions,
    }
