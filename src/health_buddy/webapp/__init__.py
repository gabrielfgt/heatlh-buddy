"""Camada web de produção (FastAPI + Jinja2 + HTMX).

Reaproveita todo o core `health_buddy` (pipelines, orquestração, schemas) e expõe
uma UI de sistema clínico real: login, menu lateral, home de triagem, páginas por
modalidade (vídeo, áudio, sinais vitais) e diagnóstico multimodal fundido.

Sobe com:  uvicorn health_buddy.webapp.main:app
"""
