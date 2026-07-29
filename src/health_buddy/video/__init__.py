"""Análise de vídeo clínico (fisioterapia): pose → cinemática → desvios.

A inteligência (ângulos articulares, ROM, simetria, contagem de repetições, regras)
é NumPy/SciPy puro e roda offline. A extração de pose (MediaPipe) e a detecção de
objetos (YOLOv8) ficam atrás de adapters opcionais.

Limitação declarada: ROM a partir de pose 2D NÃO é robusto a ângulo de câmera
(foreshortening) — exige enquadramento com o plano do movimento paralelo à câmera.
A contagem de repetições tolera ângulo. Ver docs/relatorio_tecnico.md.
"""

from health_buddy.video.kinematics import JOINTS, angle_at, joint_angle_series, symmetry_index
from health_buddy.video.rep_counter import count_reps

__all__ = ["JOINTS", "angle_at", "joint_angle_series", "symmetry_index", "count_reps"]
