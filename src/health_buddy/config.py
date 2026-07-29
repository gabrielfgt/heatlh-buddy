"""Configuração central — uma única fonte de verdade, validada na subida.

Objetivo de projeto: **configurar o sistema é escolher um provedor e preencher
as variáveis daquele provedor**. Nada de chave espalhada por módulo, nada de
serviço que parece configurado e estoura no meio de uma requisição.

Provedores suportados
---------------------
LLM      : `azure` (Azure OpenAI) · `openai` (API pública) · `off`
Fala     : `azure` (Azure AI Speech) · `whisper` (OpenAI Whisper) · `off`
Idioma   : `azure` (Text Analytics for Health) · `off` (léxico local pt-BR)

Cada um resolve por `auto` (o padrão): usa Azure se estiver configurado, senão
OpenAI, senão desliga. `HB_ENV=production` endurece os defaults e transforma
configuração incompleta em erro de subida em vez de surpresa em runtime.

Segredos podem vir de variáveis de ambiente, de um `.env` ou do **Azure Key
Vault** (`AZURE_KEY_VAULT_URL` + Managed Identity) — ver `resolve_secrets()`.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from health_buddy.errors import ConfigurationError

# --------------------------------------------------------------------------- #
# Diretórios — sobrescrevíveis por env para a imagem de container não depender
# do layout do repositório (instalação não-editável move `parents[2]`).
# --------------------------------------------------------------------------- #
REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = Path(os.environ.get("HB_CONFIG_DIR") or REPO_ROOT / "config")
DATA_DIR = Path(os.environ.get("HB_DATA_DIR") or REPO_ROOT / "data")
ARTIFACTS_DIR = Path(os.environ.get("HB_ARTIFACTS_DIR") or REPO_ROOT / "artifacts")

# Sentinela, não segredo: `require_production_ready()` aborta a subida se este valor
# sobreviver em HB_ENV=production.
_INSECURE_SECRET = "health-buddy-dev-secret-nao-use-em-producao"  # noqa: S105

Provider = Literal["auto", "azure", "openai", "whisper", "off"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    # ------------------------------------------------------------- ambiente
    env: Literal["development", "production"] = Field(
        default="development",
        validation_alias=AliasChoices("HB_ENV", "env", "environment"),
        description="Em 'production' os defaults inseguros passam a ser erro de subida.",
    )
    secret_key: str = Field(
        default=_INSECURE_SECRET,
        validation_alias=AliasChoices("HB_SECRET_KEY", "secret_key"),
        description="Assina o cookie de sessão. OBRIGATÓRIO em produção.",
    )

    # -------------------------------------------------------------- LLM
    llm_provider: Provider = Field(
        default="auto", description="auto | azure | openai | off"
    )
    llm_model: str = Field(
        default="gpt-4.1",
        description="Modelo (OpenAI) ou nome-base do modelo. NÃO usar gpt-4o (aposentado no "
        "Azure OpenAI em 2026).",
    )
    llm_temperature: float = 0.1
    llm_timeout_s: float = Field(default=60.0, description="Timeout por chamada ao LLM.")
    embedding_model: str = "text-embedding-3-small"

    # OpenAI público
    openai_api_key: str | None = None

    # Azure OpenAI
    azure_openai_endpoint: str | None = Field(
        default=None, description="Ex.: https://meu-aoai.openai.azure.com/"
    )
    azure_openai_api_key: str | None = None
    azure_openai_deployment: str | None = Field(
        default=None, description="Nome do *deployment* do chat (não do modelo)."
    )
    azure_openai_embedding_deployment: str | None = None
    azure_openai_api_version: str = "2024-10-21"

    # ------------------------------------------------------------- Fala (STT)
    speech_provider: Provider = Field(
        default="auto", description="auto | azure | whisper | off"
    )
    azure_speech_key: str | None = None
    azure_speech_region: str | None = Field(default=None, description="Ex.: brazilsouth")
    azure_speech_endpoint: str | None = Field(
        default=None, description="Alternativa ao par key+region (endpoint privado)."
    )
    azure_speech_language: str = "pt-BR"

    # -------------------------------------------------- Idioma (TA4H/sentimento)
    language_provider: Provider = Field(default="auto", description="auto | azure | off")
    azure_language_endpoint: str | None = None
    azure_language_key: str | None = None
    azure_language_code: str = "pt"

    # ------------------------------------------------- Identidade / segredos Azure
    azure_use_managed_identity: bool = Field(
        default=False,
        description="Autentica Azure OpenAI e AI Language via Managed Identity "
        "(DefaultAzureCredential) em vez de chave. Recomendado em Container Apps.",
    )
    azure_key_vault_url: str | None = Field(
        default=None,
        description="Se definido, segredos ausentes são buscados no Key Vault "
        "(nomes em kebab-case, ex.: 'azure-openai-api-key').",
    )

    # ------------------------------------------------------------ persistência
    database_url: str = Field(
        default="",
        description="SQLAlchemy URL. Vazio → SQLite em ARTIFACTS_DIR. "
        "Ex. produção: postgresql+psycopg://user:pw@host:5432/healthbuddy?sslmode=require",
    )
    db_path: str | None = Field(
        default=None, description="DEPRECADO — use DATABASE_URL. Mantido por compatibilidade."
    )
    db_pool_size: int = 5
    db_echo: bool = False

    # ------------------------------------------------------------------- visão
    yolo_weights: str = Field(
        default="yolov8n.pt",
        description="Pesos do detector de objetos. Em container, aponte para um arquivo "
        "local (ex.: /opt/models/yolov8n.pt) — baixar em runtime não funciona sem rede.",
    )

    # --------------------------------------------------- alertas (equipe médica)
    # Sem nenhum destino aqui, o alerta clínico não sai do processo: fica na
    # trilha de auditoria e na tela, e `doctor` reporta a capacidade como ausente.
    alert_webhook_url: str | None = Field(
        default=None,
        description="Webhook de entrada do Teams/Slack (ou endpoint próprio) que recebe o alerta.",
    )
    alert_smtp_host: str | None = Field(
        default=None, description="Host SMTP para alerta por e-mail (ex.: smtp.sendgrid.net:587)."
    )
    alert_email_to: str | None = Field(default=None, description="Destinatário do alerta por e-mail.")
    alert_email_from: str = "healthbuddy@hospital.local"
    alert_min_band: Literal["amber", "red"] = Field(
        default="amber", description="Banda mínima que dispara notificação externa."
    )
    alert_timeout_s: float = Field(
        default=5.0, description="Timeout por tentativa de entrega. Nunca bloqueia a análise clínica."
    )
    alert_attempts: int = Field(default=2, description="Tentativas por destino antes de marcar falha.")
    alert_console: bool = Field(
        default=False, description="Também imprime o alerta no stdout (útil em dev e no container)."
    )

    # ---------------------------------------------------------------- uploads
    max_audio_upload_mb: float = Field(default=25.0, description="Limite de áudio por envio.")
    max_video_upload_mb: float = Field(default=200.0, description="Limite de vídeo por envio.")
    max_csv_upload_mb: float = Field(default=10.0, description="Limite de CSV de vitais.")
    max_csv_rows: int = Field(default=50_000, description="Linhas de CSV aceitas (acima disso, erro).")

    # ---------------------------------------------------------------- runtime
    force_mock_services: bool = Field(
        default=False,
        description="Desliga TODO provedor externo (testes/demo determinísticos). "
        "Não habilita substituição de mídia real por sintética.",
    )
    allow_synthetic_examples: bool = Field(
        default=True,
        description="Permite os botões de 'analisar exemplo' (dados sintéticos rotulados). "
        "Desligue em produção clínica.",
    )
    seed_demo_patients: bool = Field(
        default=True, description="Cria pacientes fictícios de vitrine na primeira subida."
    )
    demo_password: str | None = Field(
        default=None, description="Senha dos usuários de demonstração. OBRIGATÓRIA em produção."
    )
    replay_speed: float = Field(default=100.0, description="Aceleração do replay de streaming.")

    # ------------------------------------------------------------ limiares
    news2_amber_threshold: int = 5
    news2_red_threshold: int = 7

    # ======================================================= resolução de modo
    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def _azure_openai_configured(self) -> bool:
        if not (self.azure_openai_endpoint and self.azure_openai_deployment):
            return False
        return bool(self.azure_openai_api_key) or self.azure_use_managed_identity

    @property
    def llm_mode(self) -> Literal["azure", "openai", "off"]:
        """Provedor de LLM efetivo depois de resolver `auto` e o modo offline."""
        if self.force_mock_services or self.llm_provider == "off":
            return "off"
        if self.llm_provider == "azure":
            return "azure" if self._azure_openai_configured else "off"
        if self.llm_provider == "openai":
            return "openai" if self.openai_api_key else "off"
        if self._azure_openai_configured:
            return "azure"
        if self.openai_api_key:
            return "openai"
        return "off"

    @property
    def speech_mode(self) -> Literal["azure", "whisper", "off"]:
        if self.force_mock_services or self.speech_provider == "off":
            return "off"
        azure_ok = bool(self.azure_speech_key and (self.azure_speech_region or self.azure_speech_endpoint))
        if self.speech_provider == "azure":
            return "azure" if azure_ok else "off"
        if self.speech_provider == "whisper":
            return "whisper" if self.openai_api_key else "off"
        if azure_ok:
            return "azure"
        if self.openai_api_key:
            return "whisper"
        return "off"

    @property
    def language_mode(self) -> Literal["azure", "off"]:
        if self.force_mock_services or self.language_provider == "off":
            return "off"
        ok = bool(self.azure_language_endpoint) and (
            bool(self.azure_language_key) or self.azure_use_managed_identity
        )
        if self.language_provider == "azure":
            return "azure" if ok else "off"
        return "azure" if ok else "off"

    # Compatibilidade com o código/relatório anteriores.
    @property
    def llm_enabled(self) -> bool:
        return self.llm_mode != "off"

    @property
    def azure_speech_enabled(self) -> bool:
        return self.speech_mode == "azure"

    @property
    def azure_language_enabled(self) -> bool:
        return self.language_mode == "azure"

    @property
    def alerting_configured(self) -> bool:
        """Existe pelo menos um destino externo capaz de avisar a equipe médica."""
        return bool(self.alert_webhook_url or (self.alert_smtp_host and self.alert_email_to))

    # ======================================================= persistência
    @property
    def sqlalchemy_url(self) -> str:
        """URL normalizada do banco. `db_path` legado é traduzido para SQLite."""
        if self.database_url.strip():
            return _normalize_db_url(self.database_url.strip())
        if self.db_path:
            return _normalize_db_url(self.db_path)
        ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
        return f"sqlite+pysqlite:///{ARTIFACTS_DIR / 'health_buddy.db'}"

    @property
    def db_is_sqlite(self) -> bool:
        return self.sqlalchemy_url.startswith("sqlite")

    # ======================================================= validação
    @model_validator(mode="after")
    def _check_coherence(self) -> Settings:
        """Rejeita combinações incoerentes na construção (erro de digitação de env)."""
        if self.llm_provider == "azure" and not self._azure_openai_configured:
            raise ValueError(
                "LLM_PROVIDER=azure exige AZURE_OPENAI_ENDPOINT + AZURE_OPENAI_DEPLOYMENT e "
                "(AZURE_OPENAI_API_KEY ou AZURE_USE_MANAGED_IDENTITY=true)."
            )
        if self.llm_provider == "openai" and not self.openai_api_key:
            raise ValueError("LLM_PROVIDER=openai exige OPENAI_API_KEY.")
        if self.speech_provider == "azure" and not (
            self.azure_speech_key and (self.azure_speech_region or self.azure_speech_endpoint)
        ):
            raise ValueError(
                "SPEECH_PROVIDER=azure exige AZURE_SPEECH_KEY + (AZURE_SPEECH_REGION ou "
                "AZURE_SPEECH_ENDPOINT)."
            )
        if self.speech_provider == "whisper" and not self.openai_api_key:
            raise ValueError("SPEECH_PROVIDER=whisper exige OPENAI_API_KEY.")
        if self.language_provider == "azure" and self.language_mode == "off":
            raise ValueError(
                "LANGUAGE_PROVIDER=azure exige AZURE_LANGUAGE_ENDPOINT e "
                "(AZURE_LANGUAGE_KEY ou AZURE_USE_MANAGED_IDENTITY=true)."
            )
        return self

    def production_problems(self) -> list[str]:
        """Falhas que impedem uso produtivo. Vazio ⇒ pode subir em produção."""
        problems: list[str] = []
        if self.secret_key == _INSECURE_SECRET or len(self.secret_key) < 32:
            problems.append(
                "HB_SECRET_KEY ausente, default ou curta (mín. 32 chars). "
                "Gere com: python -c 'import secrets;print(secrets.token_urlsafe(48))'"
            )
        if not self.demo_password:
            problems.append(
                "DEMO_PASSWORD não definida — o login usaria a senha pública 'saude123'."
            )
        if self.db_is_sqlite:
            problems.append(
                "DATABASE_URL aponta para SQLite. Em Container Apps com mais de uma réplica "
                "use Postgres (postgresql+psycopg://...), senão cada réplica terá seu próprio banco."
            )
        if self.llm_mode == "openai":
            problems.append(
                "LLM em OpenAI público. Para dado de saúde use Azure OpenAI + BAA "
                "(AZURE_OPENAI_ENDPOINT/DEPLOYMENT)."
            )
        if self.llm_mode == "off":
            problems.append(
                "Nenhum LLM configurado — os relatórios sairão no formato determinístico."
            )
        if self.allow_synthetic_examples:
            problems.append(
                "ALLOW_SYNTHETIC_EXAMPLES=true — botões de exemplo sintético visíveis "
                "na interface clínica. Recomendado 'false' em produção."
            )
        if self.seed_demo_patients:
            problems.append("SEED_DEMO_PATIENTS=true — pacientes fictícios seriam criados.")
        return problems

    def require_production_ready(self) -> None:
        """Fail-fast: em `HB_ENV=production`, configuração frouxa aborta a subida."""
        if not self.is_production:
            return
        blocking = [
            p
            for p in self.production_problems()
            if p.startswith(("HB_SECRET_KEY", "DEMO_PASSWORD", "SEED_DEMO_PATIENTS"))
        ]
        if blocking:
            raise ConfigurationError(
                "HB_ENV=production com configuração inválida:\n  - " + "\n  - ".join(blocking)
            )


def _normalize_db_url(raw: str) -> str:
    """Aceita caminho de arquivo, ':memory:' ou URL SQLAlchemy e devolve URL válida."""
    if raw == ":memory:":
        return "sqlite+pysqlite:///:memory:"
    if "://" not in raw:  # caminho de arquivo (compat. com DB_PATH legado)
        path = Path(raw)
        if not path.is_absolute():
            path = REPO_ROOT / path
        path.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite+pysqlite:///{path}"
    # Aliases comuns → driver explícito (evita depender do default do SQLAlchemy).
    for prefix, replacement in (
        ("postgres://", "postgresql+psycopg://"),
        ("postgresql://", "postgresql+psycopg://"),
        ("sqlite://", "sqlite+pysqlite://"),
    ):
        if raw.startswith(prefix) and "+" not in raw.split("://", 1)[0]:
            return replacement + raw.split("://", 1)[1]
    return raw


# --------------------------------------------------------------------------- #
# Azure Key Vault — preenche segredos ausentes antes de construir as Settings
# --------------------------------------------------------------------------- #
_VAULT_SECRETS = {
    "AZURE_OPENAI_API_KEY": "azure-openai-api-key",
    "OPENAI_API_KEY": "openai-api-key",
    "AZURE_SPEECH_KEY": "azure-speech-key",
    "AZURE_LANGUAGE_KEY": "azure-language-key",
    "DATABASE_URL": "database-url",
    "HB_SECRET_KEY": "hb-secret-key",
    "DEMO_PASSWORD": "demo-password",
}


def resolve_secrets() -> list[str]:
    """Busca no Key Vault os segredos ainda ausentes no ambiente.

    Chamada antes de `Settings()` em `get_settings()`. Silenciosa quando o vault
    não está configurado; erra alto quando está configurado e falha (não faz
    sentido subir achando que tem chave). Devolve os nomes resolvidos.
    """
    vault_url = os.environ.get("AZURE_KEY_VAULT_URL", "").strip()
    if not vault_url:
        return []
    try:
        from azure.identity import DefaultAzureCredential
        from azure.keyvault.secrets import SecretClient
    except ImportError as exc:  # pragma: no cover - depende do extra [azure]
        raise ConfigurationError(
            "AZURE_KEY_VAULT_URL definido mas o extra [azure] não está instalado. "
            'Instale com: pip install "health-buddy[azure]"'
        ) from exc

    client = SecretClient(vault_url=vault_url, credential=DefaultAzureCredential())
    resolved: list[str] = []
    for env_name, secret_name in _VAULT_SECRETS.items():
        if os.environ.get(env_name):
            continue
        try:  # pragma: no cover - requer vault real
            value = client.get_secret(secret_name).value
        except Exception:  # noqa: BLE001, S112 - segredo opcional ausente no vault
            continue
        if value:
            os.environ[env_name] = value
            resolved.append(secret_name)
    return resolved


@lru_cache
def get_settings() -> Settings:
    resolve_secrets()
    return Settings()


def reload_settings() -> Settings:
    """Limpa o cache e reconstrói (usado por testes e pelo `doctor`)."""
    get_settings.cache_clear()
    return get_settings()
