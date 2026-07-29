"""Health Buddy — monitoramento clínico multimodal.

Pacote com núcleos determinísticos (vitais, fusão, cinemática, features acústicas)
que rodam offline, e adapters mockáveis para serviços gerenciados (Azure, OpenAI).
"""

from __future__ import annotations

__version__ = "0.1.0"

from health_buddy import schemas  # noqa: F401

__all__ = ["schemas", "__version__"]
