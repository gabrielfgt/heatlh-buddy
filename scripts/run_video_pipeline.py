"""Roda o pipeline de vídeo (fisioterapia).

Com --video: extrai pose via MediaPipe (requer extra [video]).
Sem --video: usa pose sintética (offline), permitindo demonstrar as regras.

Ex.: python scripts/run_video_pipeline.py --exercise squat --synthetic-rom 45 --asymmetry 0.4
"""

from __future__ import annotations

import argparse


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", help="caminho do .mp4 (usa MediaPipe)")
    ap.add_argument("--exercise", default="squat")
    ap.add_argument("--patient", default="UTI-001")
    ap.add_argument("--synthetic-rom", type=float, default=45.0)
    ap.add_argument("--asymmetry", type=float, default=0.4)
    args = ap.parse_args()

    if args.video:
        from health_buddy.video.pipeline import analyze_video_file

        res = analyze_video_file(args.video, exercise=args.exercise, patient_id=args.patient)
    else:
        from health_buddy.synthetic.pose import generate_exercise
        from health_buddy.video.pipeline import analyze_landmarks

        lm = generate_exercise(args.exercise, n_reps=6, fps=15, rom=args.synthetic_rom,
                               asymmetry=args.asymmetry, tremor=0.006, seed=7)
        res = analyze_landmarks(lm, exercise=args.exercise, patient_id=args.patient)

    print(f"exercício: {res.exercise} | reps: {res.reps} | ROM min: {res.rom_min:.0f} "
          f"| simetria: {res.symmetry:.1f}")
    print("eventos:")
    for e in res.events:
        print(f"  [{e.severity.value}] {e.event_type}: {e.explanation}")
    if not res.events:
        print("  (nenhum desvio)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
