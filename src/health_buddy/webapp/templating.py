"""Configuração de templates Jinja2 + contexto comum + navegação."""

from __future__ import annotations

from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from health_buddy.config import get_settings
from health_buddy.webapp.deps import current_user
from health_buddy.webapp.markdown_min import render_markdown

BASE_DIR = Path(__file__).parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

# --- Ícones inline (stroke, 24x24) ---
_ICONS = {
    "patients": '<circle cx="9" cy="8" r="3"/><path d="M4 20c0-3 2.5-5 5-5s5 2 5 5"/><path d="M16 6a3 3 0 0 1 0 6M20 20c0-2.4-1.4-4.2-3.5-4.8"/>',
    "plus": '<circle cx="12" cy="12" r="9"/><path d="M12 8v8M8 12h8"/>',
    "video": '<rect x="3" y="6" width="12" height="12" rx="2"/><path d="M15 10l6-3v10l-6-3z"/>',
    "audio": '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3M8 21h8"/>',
    "vitals": '<path d="M3 12h4l2-6 3 12 2-8 2 4h5"/>',
    "prescription": '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4"/><path d="M9 12h6M9 16h4"/>',
    "fusion": '<circle cx="6" cy="6" r="2"/><circle cx="6" cy="18" r="2"/><circle cx="19" cy="12" r="2"/><path d="M8 6h3a4 4 0 0 1 4 4M8 18h3a4 4 0 0 0 4-4"/>',
}

NAV = [
    {"label": "Pacientes", "href": "/", "icon": "patients", "badge": None},
    {"label": "Novo paciente", "href": "/pacientes/novo", "icon": "plus", "badge": None},
]

BAND_PT = {"green": "Estável", "amber": "Atenção", "red": "Crítico"}
SEV_PT = {"info": "Info", "low": "Baixa", "medium": "Média", "high": "Alta", "critical": "Crítica"}
MOD_PT = {"vital": "Sinais vitais", "video": "Vídeo", "audio": "Áudio", "prescription": "Prescrições"}


def _band_value(band) -> str:
    return band.value if hasattr(band, "value") else str(band)


templates.env.filters["markdown"] = render_markdown
templates.env.filters["band_pt"] = lambda b: BAND_PT.get(_band_value(b), _band_value(b))
templates.env.filters["sev_pt"] = lambda s: SEV_PT.get(_band_value(s), _band_value(s))
templates.env.filters["mod_pt"] = lambda m: MOD_PT.get(_band_value(m), _band_value(m))
templates.env.filters["bandval"] = _band_value
templates.env.globals["icons"] = _ICONS


def render(request: Request, name: str, status_code: int = 200, **ctx):
    """Contexto comum + estado real dos provedores (nada de "mock_mode" genérico).

    A interface mostra qual provedor está ativo por modalidade, para o clínico
    saber o que produziu cada número — a mesma informação que vai na proveniência
    de cada análise.
    """
    settings = get_settings()
    data = {
        "user": current_user(request),
        "nav": NAV,
        "path": request.url.path,
        "env": settings.env,
        "is_production": settings.is_production,
        "gpt_live": settings.llm_enabled,
        "llm_provider": settings.llm_mode,
        "speech_provider": settings.speech_mode,
        "language_provider": settings.language_mode,
        "azure_live": settings.azure_speech_enabled or settings.azure_language_enabled,
        "allow_examples": settings.allow_synthetic_examples,
        "nav_badges": {"red": 0, "amber": 0},
    }
    data.update(ctx)
    return templates.TemplateResponse(request=request, name=name, context=data, status_code=status_code)
