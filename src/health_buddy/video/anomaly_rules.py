"""Motor de regras de desvio de movimento, dirigido por YAML de exercício.

Regras interpretáveis (um fisioterapeuta consegue auditar o limiar) sobre features
cinemáticas: ROM por repetição, simetria L/R, velocidade angular e contagem de
repetições. Cada desvio vira um HealthEvent no esquema canônico.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np
import yaml

from health_buddy.config import CONFIG_DIR
from health_buddy.schemas import HealthEvent, Modality, Severity
from health_buddy.video.kinematics import angular_velocity, joint_angle_series, symmetry_index
from health_buddy.video.rep_counter import count_reps


@dataclass
class ExerciseConfig:
    name: str
    target_joint: str
    mirror_joint: str | None = None
    expected_rom_min: float = 70.0
    symmetry_max: float = 12.0
    peak_velocity_max: float = 200.0
    min_reps: int = 3
    fps: float = 15.0


def load_exercise(name: str) -> ExerciseConfig:
    path = CONFIG_DIR / "exercises" / f"{name}.yaml"
    with open(path) as fh:
        cfg = yaml.safe_load(fh)
    return ExerciseConfig(**cfg)


@dataclass
class VideoSessionResult:
    exercise: str
    reps: int
    rom_mean: float
    rom_min: float
    symmetry: float
    peak_velocity: float
    events: list[HealthEvent] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)


def _severity_for_gap(gap_ratio: float) -> Severity:
    if gap_ratio >= 0.4:
        return Severity.HIGH
    if gap_ratio >= 0.15:
        return Severity.MEDIUM
    return Severity.LOW


def evaluate(
    landmarks: np.ndarray,
    exercise: ExerciseConfig,
    patient_id: str,
    base_timestamp: datetime | None = None,
) -> VideoSessionResult:
    ts = base_timestamp or datetime.now(timezone.utc)
    fps = exercise.fps

    target = joint_angle_series(landmarks, exercise.target_joint)
    rep = count_reps(target, fps=fps)
    vel = angular_velocity(target, fps)
    peak_vel = float(np.max(np.abs(vel))) if vel.size else 0.0

    sym = float("nan")
    if exercise.mirror_joint:
        mirror = joint_angle_series(landmarks, exercise.mirror_joint)
        sym = symmetry_index(target, mirror)

    events: list[HealthEvent] = []

    # (1) ROM reduzido
    if rep.count > 0 and not np.isnan(rep.rom_min) and rep.rom_min < exercise.expected_rom_min:
        gap = (exercise.expected_rom_min - rep.rom_min) / exercise.expected_rom_min
        worst_rep = int(np.argmin(rep.rom_per_rep)) + 1 if rep.rom_per_rep else 0
        events.append(
            HealthEvent(
                patient_id=patient_id,
                modality=Modality.VIDEO,
                timestamp=ts,
                event_type="rom_reduzido",
                severity=_severity_for_gap(gap),
                confidence=min(1.0, 0.5 + gap),
                source="video_rules",
                metrics={
                    "joint": exercise.target_joint,
                    "rom_min": round(rep.rom_min, 1),
                    "expected_min": exercise.expected_rom_min,
                    "worst_rep": worst_rep,
                },
                explanation=(
                    f"ROM de {exercise.target_joint} caiu para {rep.rom_min:.0f}° na repetição "
                    f"{worst_rep} (esperado ≥ {exercise.expected_rom_min:.0f}°)"
                ),
            )
        )

    # (2) Assimetria L/R
    if not np.isnan(sym) and sym > exercise.symmetry_max:
        events.append(
            HealthEvent(
                patient_id=patient_id,
                modality=Modality.VIDEO,
                timestamp=ts,
                event_type="assimetria",
                severity=Severity.MEDIUM,
                confidence=min(1.0, sym / (2 * exercise.symmetry_max)),
                source="video_rules",
                metrics={"symmetry_deg": round(sym, 1), "max": exercise.symmetry_max},
                explanation=f"Assimetria L/R de {sym:.0f}° (limite {exercise.symmetry_max:.0f}°)",
            )
        )

    # (3) Movimento abrupto (tremor/compensação)
    if peak_vel > exercise.peak_velocity_max:
        events.append(
            HealthEvent(
                patient_id=patient_id,
                modality=Modality.VIDEO,
                timestamp=ts,
                event_type="movimento_abrupto",
                severity=Severity.LOW,
                confidence=0.6,
                source="video_rules",
                metrics={"peak_velocity": round(peak_vel, 0), "max": exercise.peak_velocity_max},
                explanation=f"Pico de velocidade angular {peak_vel:.0f}°/s (tremor/compensação)",
            )
        )

    # (4) Repetições insuficientes
    if rep.count < exercise.min_reps:
        events.append(
            HealthEvent(
                patient_id=patient_id,
                modality=Modality.VIDEO,
                timestamp=ts,
                event_type="repeticoes_insuficientes",
                severity=Severity.LOW,
                confidence=0.7,
                source="video_rules",
                metrics={"reps": rep.count, "min": exercise.min_reps},
                explanation=f"Apenas {rep.count} repetições (mínimo {exercise.min_reps})",
            )
        )

    return VideoSessionResult(
        exercise=exercise.name,
        reps=rep.count,
        rom_mean=rep.rom_mean,
        rom_min=rep.rom_min,
        symmetry=sym,
        peak_velocity=peak_vel,
        events=events,
        metrics={**rep.as_metrics(), "symmetry_deg": None if np.isnan(sym) else round(sym, 1),
                 "peak_velocity": round(peak_vel, 0)},
    )
