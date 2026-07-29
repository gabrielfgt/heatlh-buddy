"""Rotas de autenticação (login/logout)."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from health_buddy.webapp.deps import current_user
from health_buddy.webapp.security import authenticate, demo_credentials
from health_buddy.webapp.templating import render

router = APIRouter()


def _demo_ctx() -> dict[str, str | None]:
    """Credenciais de vitrine — `None` em produção, e a tela não as exibe."""
    creds = demo_credentials()
    return {
        "demo_email": creds[0] if creds else None,
        "demo_password": creds[1] if creds else None,
    }


@router.get("/login", include_in_schema=False)
def login_page(request: Request):
    if current_user(request):
        return RedirectResponse("/", status_code=303)
    return render(request, "login.html", error=None, **_demo_ctx())


@router.post("/login", include_in_schema=False)
def login_submit(request: Request, email: str = Form(...), password: str = Form(...)):
    user = authenticate(email, password)
    if user is None:
        return render(
            request, "login.html", error="E-mail ou senha inválidos.",
            status_code=401, **_demo_ctx(),
        )
    request.session["user"] = user.email
    return RedirectResponse("/", status_code=303)


@router.post("/logout", include_in_schema=False)
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)
