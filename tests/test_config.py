"""Testes da configuração — a superfície que o operador realmente toca.

Cobrem as três coisas que faziam o deploy falhar em runtime:
1. resolução de provedor (`auto` → Azure → OpenAI → off) sem ambiguidade;
2. combinação incoerente de env rejeitada na construção, não no meio de um request;
3. `HB_ENV=production` bloqueando defaults inseguros na subida.
"""

from __future__ import annotations

import pytest

from health_buddy.config import Settings, _normalize_db_url
from health_buddy.errors import ConfigurationError

_AZURE = {
    "azure_openai_endpoint": "https://exemplo.openai.azure.com/",
    "azure_openai_deployment": "gpt41",
    "azure_openai_api_key": "k",
}


def _settings(**kw) -> Settings:
    # `_env_file=None` isola do .env do desenvolvedor.
    base = {"force_mock_services": False, "seed_demo_patients": False}
    return Settings(_env_file=None, **{**base, **kw})


# ------------------------------------------------------------ resolução de modo
def test_auto_prefers_azure_openai_over_public_openai():
    s = _settings(**_AZURE, openai_api_key="sk-x")
    assert s.llm_mode == "azure"


def test_auto_falls_back_to_openai_then_off():
    assert _settings(openai_api_key="sk-x").llm_mode == "openai"
    assert _settings().llm_mode == "off"


def test_force_mock_disables_every_provider():
    s = _settings(**_AZURE, azure_speech_key="k", azure_speech_region="brazilsouth",
                  force_mock_services=True)
    assert (s.llm_mode, s.speech_mode, s.language_mode) == ("off", "off", "off")


def test_speech_auto_prefers_azure_then_whisper():
    assert _settings(azure_speech_key="k", azure_speech_region="brazilsouth").speech_mode == "azure"
    assert _settings(openai_api_key="sk-x").speech_mode == "whisper"
    assert _settings().speech_mode == "off"


def test_managed_identity_replaces_the_azure_openai_key():
    s = _settings(
        azure_openai_endpoint="https://x.openai.azure.com/",
        azure_openai_deployment="gpt41",
        azure_use_managed_identity=True,
    )
    assert s.llm_mode == "azure"  # sem chave nenhuma


# ----------------------------------------------------------------- incoerência
@pytest.mark.parametrize(
    "kw",
    [
        {"llm_provider": "azure"},  # sem endpoint/deployment
        {"llm_provider": "openai"},  # sem OPENAI_API_KEY
        {"speech_provider": "azure"},  # sem key/region
        {"speech_provider": "whisper"},  # sem OPENAI_API_KEY
        {"language_provider": "azure"},  # sem endpoint
    ],
)
def test_explicit_provider_without_its_credentials_is_rejected(kw):
    with pytest.raises(ValueError):
        _settings(**kw)


# -------------------------------------------------------------------- produção
def test_production_blocks_insecure_defaults():
    s = _settings(env="production")
    with pytest.raises(ConfigurationError) as exc:
        s.require_production_ready()
    assert "HB_SECRET_KEY" in str(exc.value)


def test_production_accepts_a_hardened_configuration():
    s = _settings(
        env="production",
        secret_key="x" * 48,
        demo_password="uma-senha-forte",
        seed_demo_patients=False,
        database_url="postgresql+psycopg://u:p@host:5432/db",
        allow_synthetic_examples=False,
        **_AZURE,
    )
    s.require_production_ready()  # não levanta
    assert s.production_problems() == []


def test_production_problems_flag_sqlite_and_public_openai():
    s = _settings(env="production", secret_key="x" * 48, demo_password="p",
                  seed_demo_patients=False, allow_synthetic_examples=False,
                  openai_api_key="sk-x")
    problems = " ".join(s.production_problems())
    assert "SQLite" in problems and "OpenAI" in problems


# ------------------------------------------------------------------ banco
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (":memory:", "sqlite+pysqlite:///:memory:"),
        ("postgres://u:p@h:5432/d", "postgresql+psycopg://u:p@h:5432/d"),
        ("postgresql://u:p@h:5432/d", "postgresql+psycopg://u:p@h:5432/d"),
        ("postgresql+psycopg://u:p@h:5432/d", "postgresql+psycopg://u:p@h:5432/d"),
    ],
)
def test_database_url_normalisation(raw, expected):
    assert _normalize_db_url(raw) == expected


def test_legacy_db_path_still_maps_to_sqlite(tmp_path):
    s = _settings(db_path=str(tmp_path / "legado.db"))
    assert s.sqlalchemy_url.startswith("sqlite+pysqlite:///")
    assert s.db_is_sqlite
