"""Roda o pipeline de áudio (consulta).

Com --wav: carrega o arquivo (requer extra [audio] p/ formatos não-PCM).
Sem --wav: usa voz sintética (offline).

Ex.: python scripts/run_audio_pipeline.py --preset alterada
"""

from __future__ import annotations

import argparse


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wav", help="caminho do .wav")
    ap.add_argument("--preset", default="alterada", choices=["normal", "alterada"])
    ap.add_argument("--patient", default="UTI-001")
    args = ap.parse_args()

    from health_buddy.audio.pipeline import analyze_audio

    if args.wav:
        from health_buddy.audio.preprocess import load_wav, resample

        sig, sr = load_wav(args.wav)
        sig, sr = resample(sig, sr)
        res = analyze_audio(sig, sr=sr, patient_id=args.patient, audio_path=args.wav)
    else:
        from health_buddy.synthetic.audio import generate_case

        wav = generate_case(args.preset, seed=5)
        vowel = generate_case(args.preset, seed=6, pause_ratio=0.0, duration=3.0)
        res = analyze_audio(wav, sr=16000, patient_id=args.patient, sustained_vowel=vowel)

    f = res.features
    print(f"F0 {f.f0_mean:.0f}Hz | jitter {f.jitter_local*100:.2f}% | HNR {f.hnr_db:.1f}dB "
          f"| CPPS {f.cpps:.2f} | pausas {f.n_pauses}")
    print(f"sentimento: {res.sentiment} | termos críticos: {res.critical_terms}")
    print("--- transcrição ---")
    print(res.transcript_text())
    print("--- eventos ---")
    for e in res.events:
        print(f"  [{e.severity.value}] {e.event_type}: {e.explanation}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
