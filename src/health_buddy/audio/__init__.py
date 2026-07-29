"""Análise de áudio/voz: transcrição (Azure) + biomarcadores acústicos.

Os biomarcadores (F0, jitter, shimmer, HNR, CPPS, pausas) são extraídos com
NumPy/SciPy — determinísticos e gratuitos. A transcrição (Azure Speech, pt-BR)
fica atrás de um adapter mockável.

Honestidade declarada: jitter/shimmer/HNR só são estáveis em VOGAL SUSTENTADA; em
fala corrente são enganosos. Por isso o pipeline separa a tarefa de vogal
sustentada (para perturbação) da fala corrente (para features prosódicas/temporais
robustas: pausas, taxa de fala, CPPS). Ver docs/relatorio_tecnico.md.
"""

from health_buddy.audio.acoustic_features import AcousticFeatures, extract_features

__all__ = ["AcousticFeatures", "extract_features"]
