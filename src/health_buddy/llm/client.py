"""Acesso ao LLM — Azure OpenAI ou OpenAI público, resolvido pela configuração.

Para dado de saúde o caminho correto é **Azure OpenAI + BAA**, autenticado por
**Managed Identity** (nenhuma chave no ambiente). A OpenAI pública fica como
atalho de desenvolvimento.

O cliente é cacheado por processo: `ChatOpenAI`/`AzureChatOpenAI` abrem pool HTTP
e recriar por chamada custa latência à toa.

Nota de modelo: **não usar `gpt-4o`** — aposentado no Azure OpenAI em 2026. O
padrão é a família GPT-4.1.
"""

from __future__ import annotations

from functools import lru_cache

from health_buddy.config import get_settings
from health_buddy.errors import ProviderUnavailable

_AAD_SCOPE = "https://cognitiveservices.azure.com/.default"


def llm_available() -> bool:
    """True quando há um provedor de LLM utilizável (não valida rede)."""
    return get_settings().llm_mode != "off"


def llm_engine_label() -> str:
    """Rótulo de proveniência exibido ao usuário."""
    mode = get_settings().llm_mode
    return {
        "azure": "Azure OpenAI",
        "openai": "OpenAI",
        "off": "relatório determinístico (sem LLM)",
    }[mode]


def get_chat_model():
    """Modelo de chat pronto para uso, conforme `LLM_PROVIDER`."""
    s = get_settings()
    mode = s.llm_mode
    if mode == "off":
        raise ProviderUnavailable(
            "LLM",
            "nenhum provedor configurado",
            "Defina AZURE_OPENAI_ENDPOINT + AZURE_OPENAI_DEPLOYMENT (recomendado) ou OPENAI_API_KEY.",
        )
    return _build_chat_model(
        mode,
        s.llm_model,
        s.llm_temperature,
        s.llm_timeout_s,
        s.azure_openai_endpoint,
        s.azure_openai_deployment,
        s.azure_openai_api_version,
        s.azure_openai_api_key,
        s.openai_api_key,
        s.azure_use_managed_identity,
    )


@lru_cache(maxsize=4)
def _build_chat_model(
    mode: str,
    model: str,
    temperature: float,
    timeout_s: float,
    azure_endpoint: str | None,
    azure_deployment: str | None,
    api_version: str,
    azure_key: str | None,
    openai_key: str | None,
    use_mi: bool,
):
    """Construção memoizada — os argumentos são os campos relevantes das settings."""
    try:
        from langchain_openai import AzureChatOpenAI, ChatOpenAI
    except ImportError as exc:  # pragma: no cover - depende do extra [llm]
        raise ProviderUnavailable(
            "LLM", "langchain-openai não instalado", 'pip install "health-buddy[llm]"'
        ) from exc

    if mode == "azure":
        kwargs = {
            "azure_endpoint": azure_endpoint,
            "azure_deployment": azure_deployment,
            "api_version": api_version,
            "model": model,
            "temperature": temperature,
            "timeout": timeout_s,
        }
        if use_mi:
            kwargs["azure_ad_token_provider"] = _token_provider()
        else:
            kwargs["api_key"] = azure_key
        return AzureChatOpenAI(**kwargs)

    return ChatOpenAI(model=model, temperature=temperature, timeout=timeout_s, api_key=openai_key)


def _token_provider():  # pragma: no cover - requer identidade Azure
    """Provedor de token AAD para Azure OpenAI sem chave (Managed Identity).

    Em Container Apps, atribua a role *Cognitive Services OpenAI User* à
    identidade gerenciada do app no recurso do Azure OpenAI.
    """
    try:
        from azure.identity import DefaultAzureCredential, get_bearer_token_provider
    except ImportError as exc:
        raise ProviderUnavailable(
            "Azure OpenAI (Managed Identity)",
            "azure-identity não instalado",
            'pip install "health-buddy[azure]"',
        ) from exc
    return get_bearer_token_provider(DefaultAzureCredential(), _AAD_SCOPE)


def reset_client_cache() -> None:
    """Descarta clientes memoizados (usado após recarregar as settings)."""
    _build_chat_model.cache_clear()
