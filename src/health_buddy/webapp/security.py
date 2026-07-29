"""Autenticação por sessão (cookie assinado) para a webapp.

Usuários fixos com senha derivada por PBKDF2 (stdlib). A senha vem de
`DEMO_PASSWORD` — obrigatória em `HB_ENV=production`, onde as credenciais também
deixam de ser exibidas e pré-preenchidas na tela de login.

Próximo passo (P2, não implementado): OIDC corporativo (Keycloak/Entra ID) com
MFA e RBAC por paciente. Hoje qualquer usuário autenticado vê todos os pacientes.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass

from health_buddy.config import get_settings

_ITERATIONS = 200_000
# Só alcançável fora de produção: em HB_ENV=production, a ausência de DEMO_PASSWORD
# aborta a subida (config.require_production_ready).
_FALLBACK_PASSWORD = "saude123"  # noqa: S105 - fallback de desenvolvimento, não segredo


def hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    salt = salt or os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)
    return salt.hex(), dk.hex()


def verify_password(password: str, salt_hex: str, hash_hex: str) -> bool:
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), _ITERATIONS)
    return hmac.compare_digest(dk.hex(), hash_hex)


@dataclass
class User:
    email: str
    name: str
    role: str
    crm: str


_PROFILES = {
    "medico@hospital.local": User(
        email="medico@hospital.local", name="Dra. Helena Prado", role="Médica intensivista", crm="CRM-SP 123456"
    ),
    "enfermagem@hospital.local": User(
        email="enfermagem@hospital.local", name="Enf. Rafael Nunes", role="Enfermeiro", crm="COREN-SP 654321"
    ),
}

def _password() -> str:
    """Senha efetiva. Em produção, `require_production_ready()` já exigiu a env."""
    return get_settings().demo_password or _FALLBACK_PASSWORD


# Credenciais (salt, hash) derivadas uma vez por processo — PBKDF2 é caro de propósito.
_CREDENTIALS: dict[str, tuple[str, str]] = {}


def _credentials() -> dict[str, tuple[str, str]]:
    if not _CREDENTIALS:
        pwd = _password()
        _CREDENTIALS.update({email: hash_password(pwd) for email in _PROFILES})
    return _CREDENTIALS


def authenticate(email: str, password: str) -> User | None:
    email = (email or "").strip().lower()
    cred = _credentials().get(email)
    if not cred:
        # Compara mesmo assim: evita revelar quais e-mails existem pelo tempo de resposta.
        verify_password(password or "", secrets.token_hex(16), secrets.token_hex(32))
        return None
    salt_hex, hash_hex = cred
    return _PROFILES[email] if verify_password(password, salt_hex, hash_hex) else None


def get_user(email: str | None) -> User | None:
    if not email:
        return None
    return _PROFILES.get(email.strip().lower())


def demo_credentials() -> tuple[str, str] | None:
    """(email, senha) para exibir no login. `None` em produção — nunca vazar senha."""
    if get_settings().is_production:
        return None
    return "medico@hospital.local", _password()
