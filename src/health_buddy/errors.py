"""Erros tipados do Health Buddy.

Princípio de projeto (P0): **nunca substituir a entrada do usuário por dado
sintético**. Se a mídia enviada não pode ser analisada de fato, o sistema falha
de forma explícita e acionável — jamais gera um resultado plausível a partir de
sinal inventado e o apresenta como medido.

Fallback PERMITIDO   : processar a entrada real com um algoritmo mais fraco
                       (ex.: léxico local em vez de Text Analytics for Health),
                       sempre declarado na proveniência da análise.
Fallback PROIBIDO    : trocar a waveform/landmarks do paciente por sintéticos.
"""

from __future__ import annotations


class HealthBuddyError(Exception):
    """Raiz da hierarquia de erros do domínio."""


class ConfigurationError(HealthBuddyError):
    """Configuração inválida ou incompleta detectada na subida (fail-fast)."""


class ProviderUnavailable(HealthBuddyError):
    """Provedor externo configurado mas inutilizável (SDK ausente, auth, rede).

    `remediation` carrega a instrução concreta para o operador — é ela que a UI
    e o `health-buddy doctor` exibem.
    """

    def __init__(self, provider: str, reason: str, remediation: str = "") -> None:
        self.provider = provider
        self.reason = reason
        self.remediation = remediation
        msg = f"{provider} indisponível: {reason}"
        if remediation:
            msg += f" — {remediation}"
        super().__init__(msg)


class MediaAnalysisError(HealthBuddyError):
    """A mídia enviada não pôde ser analisada de verdade.

    Levantada em vez de cair em dados sintéticos. A mensagem é exibida ao
    usuário, então deve ser específica e dizer o que fazer.
    """

    def __init__(self, message: str, *, remediation: str = "") -> None:
        self.remediation = remediation
        super().__init__(message if not remediation else f"{message} {remediation}")


class UnsupportedMedia(MediaAnalysisError):
    """Formato de mídia que este ambiente não sabe decodificar."""


__all__ = [
    "ConfigurationError",
    "HealthBuddyError",
    "MediaAnalysisError",
    "ProviderUnavailable",
    "UnsupportedMedia",
]
