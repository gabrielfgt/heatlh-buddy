"""Núcleo de tempo real: detecção de anomalias em sinais vitais.

Escada de detecção: NEWS2 (regras clínicas) → estatística robusta (baseline
individual) → ML de streaming (river HalfSpaceTrees), fundidos por uma política
de alerta com persistência temporal e histerese.
"""

from health_buddy.vitals.news2 import NEWS2Engine
from health_buddy.vitals.robust_stats import PatientBaselines, RobustBaseline
from health_buddy.vitals.streaming_ml import StreamingAnomalyModel
from health_buddy.vitals.window import SlidingWindow

__all__ = [
    "NEWS2Engine",
    "RobustBaseline",
    "PatientBaselines",
    "StreamingAnomalyModel",
    "SlidingWindow",
]
