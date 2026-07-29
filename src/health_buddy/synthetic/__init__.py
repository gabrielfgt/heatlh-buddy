"""Geradores de dados sintéticos.

Permitem rodar todo o fluxo multimodal OFFLINE, com anomalias controladas e
reproduzíveis (seed), sem depender de datasets credenciados. Tudo aqui é
declaradamente sintético — prova de conceito, não validação clínica.
"""

from health_buddy.synthetic.audio import generate_case as generate_voice_case
from health_buddy.synthetic.pose import generate_exercise
from health_buddy.synthetic.prescriptions import generate_prescription_history
from health_buddy.synthetic.vitals import generate_cohort, generate_patient_vitals

__all__ = [
    "generate_patient_vitals",
    "generate_cohort",
    "generate_exercise",
    "generate_voice_case",
    "generate_prescription_history",
]
