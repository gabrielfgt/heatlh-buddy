"""Dependências de autenticação da webapp."""

from __future__ import annotations

from fastapi import Request

from health_buddy.webapp.security import User, get_user


class NotAuthenticated(Exception):
    """Levantada quando uma rota protegida é acessada sem sessão válida."""


def current_user(request: Request) -> User | None:
    return get_user(request.session.get("user"))


def require_user(request: Request) -> User:
    user = current_user(request)
    if user is None:
        raise NotAuthenticated()
    return user
