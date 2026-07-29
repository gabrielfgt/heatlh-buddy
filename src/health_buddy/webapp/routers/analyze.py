"""Workspaces de análise por paciente: entrada → *Analisar* → análise da IA.

Cada modalidade é uma pipeline independente vinculada ao paciente.
URLs: `/pacientes/{id}/analise/{video|audio|vitais}`.

Contrato de erro: quando a mídia não pode ser analisada de verdade, o handler
devolve a mensagem de `MediaAnalysisError` para a tela. Nenhuma rota substitui a
mídia do usuário por dado sintético — isso só acontece no botão explícito de
"analisar exemplo".
"""

from __future__ import annotations

import math
import os
import tempfile
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse

from health_buddy.config import get_settings
from health_buddy.errors import MediaAnalysisError, ProviderUnavailable
from health_buddy.webapp import charts
from health_buddy.webapp.deps import require_user
from health_buddy.webapp.security import User
from health_buddy.webapp.services import (
    AUDIO_SCENARIOS,
    EXERCISES,
    REGISTRY,
    RX_SCENARIOS,
    URL_MOD,
    VIDEO_SEVERITIES,
    VITALS_SCENARIOS,
)
from health_buddy.webapp.templating import render

router = APIRouter(prefix="/pacientes/{patient_id}/analise")

_VITALS_CFG = [
    ("Freq. cardíaca", "hr", "bpm", (60, 100), "var(--hb-mod-vital)"),
    ("SpO₂", "spo2", "%", (94, 100), "var(--hb-mod-audio)"),
    ("Freq. respiratória", "resp_rate", "irpm", (12, 20), "var(--hb-mod-video)"),
    ("PA sistólica", "sbp", "mmHg", (100, 140), "var(--hb-series-4)"),
    ("Temperatura", "temperature", "°C", (36.0, 37.5), "var(--hb-red-solid)"),
]
_TEMPLATE = {
    "video": "analyze_video.html",
    "audio": "analyze_audio.html",
    "vital": "analyze_vitals.html",
    "prescription": "analyze_prescriptions.html",
}
_CHUNK = 1024 * 1024


def _get(patient_id: str):
    rec = REGISTRY.get_patient(patient_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Paciente não encontrado")
    return rec


def _mod(seg: str) -> str:
    mod = URL_MOD.get(seg)
    if mod is None:
        raise HTTPException(status_code=404, detail="Modalidade inválida")
    return mod


def _num(value, digits=0, suffix="") -> str:
    if value is None:
        return "—"
    try:
        f = float(value)
    except (TypeError, ValueError):
        return "—"
    return f"{f:.{digits}f}{suffix}" if math.isfinite(f) else "—"


def _redirect(patient_id: str, seg: str, erro: str = "") -> RedirectResponse:
    url = f"/pacientes/{patient_id}/analise/{seg}"
    if erro:
        url += f"?erro={quote(erro)}"
    return RedirectResponse(url, status_code=303)


async def _read_bytes(file: UploadFile | None, max_mb: float, kind: str) -> tuple[bytes | None, str | None]:
    """Lê o upload em blocos, abortando ao passar do limite (protege a memória)."""
    if file is None or not file.filename:
        return None, None
    limit = int(max_mb * 1024 * 1024)
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise MediaAnalysisError(
                f"O {kind} enviado passa do limite de {max_mb:.0f} MB.",
                remediation="Envie um arquivo menor ou ajuste o limite na configuração.",
            )
        chunks.append(chunk)
    return b"".join(chunks), file.filename


async def _spool_to_disk(file: UploadFile | None, max_mb: float) -> tuple[str | None, str | None]:
    """Grava o upload em arquivo temporário sem carregá-lo inteiro em memória.

    Necessário para vídeo: um MP4 de centenas de MB em RAM derruba a réplica.
    """
    if file is None or not file.filename:
        return None, None
    limit = int(max_mb * 1024 * 1024)
    suffix = os.path.splitext(file.filename)[1] or ".mp4"
    # delete=False de propósito: o arquivo é entregue ao extrator de pose e
    # removido pelo chamador no `finally` — daí não usar context manager.
    tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)  # noqa: SIM115
    total = 0
    try:
        while True:
            chunk = await file.read(_CHUNK)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise MediaAnalysisError(
                    f"O vídeo enviado passa do limite de {max_mb:.0f} MB.",
                    remediation="Recorte o trecho de interesse ou ajuste MAX_VIDEO_UPLOAD_MB.",
                )
            tmp.write(chunk)
    except BaseException:
        tmp.close()
        os.unlink(tmp.name)
        raise
    tmp.close()
    if total == 0:
        os.unlink(tmp.name)
        return None, None
    return tmp.name, file.filename


# ============================================================== GET workspace
@router.get("/{seg}", include_in_schema=False)
def workspace(
    request: Request, patient_id: str, seg: str, erro: str = "", user: User = Depends(require_user)
):
    rec = _get(patient_id)
    mod = _mod(seg)
    run = rec.runs.get(mod)
    settings = get_settings()
    ctx = {
        "rec": rec,
        "active_tab": seg,
        "erro": erro,
        "run": run,
        "allow_examples": settings.allow_synthetic_examples,
        "warnings": (run.view.get("warnings") if run else None) or [],
    }

    if mod == "video":
        ctx.update(exercises=EXERCISES, severities=VIDEO_SEVERITIES, scene={})
        if run:
            ctx["scene"] = run.view.get("scene") or {}
            angle = run.view.get("angle", {})
            kpis = run.view.get("kpis", {})
            ctx["angle_svg"] = charts.angle_chart(
                angle.get("target", []), angle.get("mirror", []), run.view.get("rep_indices", []),
                target_name=angle.get("target_name", ""), mirror_name=angle.get("mirror_name", ""),
            )
            ctx["kpis"] = [
                {"label": "Repetições", "value": _num(kpis.get("reps"))},
                {"label": "ROM médio", "value": _num(kpis.get("rom_mean"), 0, "°")},
                {"label": "ROM mínimo", "value": _num(kpis.get("rom_min"), 0, "°")},
                {"label": "Assimetria L/R", "value": _num(kpis.get("symmetry"), 0, "°")},
            ]
    elif mod == "audio":
        ctx.update(scenarios=AUDIO_SCENARIOS)
        if run:
            ctx.update(
                transcript=run.view.get("transcript", []),
                diarized=run.view.get("diarized", False),
                biomarkers=run.view.get("biomarkers", []),
                critical_terms=run.view.get("critical_terms", []),
            )
    elif mod == "prescription":
        ctx.update(scenarios=RX_SCENARIOS)
        if run:
            ctx.update(
                history=run.view.get("history", []),
                unparsed=run.view.get("unparsed", []),
                notes=run.view.get("notes", []),
            )
    else:  # vital
        ctx.update(scenarios=VITALS_SCENARIOS)
        if run:
            tl = run.view.get("timeline", {})
            ctx["vital_charts"] = [
                {
                    "label": label,
                    "svg": charts.mini_trend(tl.get(attr, []), label, unit, ref=ref, color=color),
                }
                for label, attr, unit, ref, color in _VITALS_CFG
            ]
            ctx["news2_svg"] = charts.news2_line(tl.get("news2", []))
            ctx["kpis"] = [
                {"label": "NEWS2 de pico", "value": tl.get("peak_news2", 0)},
                {"label": "NEWS2 atual", "value": run.view.get("current_news2", 0)},
                {"label": "Alertas", "value": tl.get("n_alerts", 0)},
                {"label": "Latência", "value": f"{tl.get('latency_median_ms', 0.0):.2f} ms"},
            ]
    return render(request, _TEMPLATE[mod], **ctx)


# ============================================================== POST run
@router.post("/video", include_in_schema=False)
async def run_video(
    request: Request,
    patient_id: str,
    file: UploadFile | None = File(default=None),
    exercise: str = Form(default="squat"),
    severity: str = Form(default="moderado"),
    source_kind: str = Form(default=""),
    user: User = Depends(require_user),
):
    _get(patient_id)
    settings = get_settings()
    path: str | None = None
    try:
        path, name = await _spool_to_disk(file, settings.max_video_upload_mb)
        kind = "upload" if path else (source_kind or "example")
        REGISTRY.analyze_video(
            patient_id, source_kind=kind, video_path=path, filename=name,
            exercise=exercise, severity=severity,
        )
    except (MediaAnalysisError, ProviderUnavailable) as exc:
        return _redirect(patient_id, "video", str(exc))
    finally:
        if path and os.path.exists(path):
            os.unlink(path)
    return _redirect(patient_id, "video")


@router.post("/audio", include_in_schema=False)
async def run_audio(
    request: Request,
    patient_id: str,
    file: UploadFile | None = File(default=None),
    scenario: str = Form(default="altered"),
    source_kind: str = Form(default="example"),
    user: User = Depends(require_user),
):
    _get(patient_id)
    settings = get_settings()
    try:
        data, name = await _read_bytes(file, settings.max_audio_upload_mb, "áudio")
        kind = source_kind if source_kind in {"record", "upload", "example"} else "example"
        if data is None:
            kind = "example"
        REGISTRY.analyze_audio(
            patient_id, source_kind=kind, file_bytes=data, filename=name, scenario=scenario
        )
    except (MediaAnalysisError, ProviderUnavailable) as exc:
        return _redirect(patient_id, "audio", str(exc))
    return _redirect(patient_id, "audio")


@router.post("/prescricoes", include_in_schema=False)
async def run_prescricoes(
    request: Request,
    patient_id: str,
    file: UploadFile | None = File(default=None),
    texto: str = Form(default=""),
    scenario: str = Form(default="alterada"),
    source_kind: str = Form(default=""),
    user: User = Depends(require_user),
):
    _get(patient_id)
    settings = get_settings()
    try:
        # Texto colado ou arquivo .txt/.csv — os dois viram a mesma linha do tempo.
        data, _ = await _read_bytes(file, settings.max_csv_upload_mb, "arquivo")
        content = texto.strip() or (data.decode("utf-8", errors="replace") if data else "")
        kind = "texto" if content else (source_kind or "example")
        REGISTRY.analyze_prescriptions(
            patient_id, source_kind=kind, text=content, scenario=scenario
        )
    except (MediaAnalysisError, ProviderUnavailable) as exc:
        return _redirect(patient_id, "prescricoes", str(exc))
    return _redirect(patient_id, "prescricoes")


@router.post("/vitais", include_in_schema=False)
async def run_vitais(
    request: Request,
    patient_id: str,
    file: UploadFile | None = File(default=None),
    scenario: str = Form(default="deterioracao"),
    user: User = Depends(require_user),
):
    _get(patient_id)
    settings = get_settings()
    try:
        data, _ = await _read_bytes(file, settings.max_csv_upload_mb, "CSV")
        REGISTRY.analyze_vitals(
            patient_id, source_kind="csv" if data else "example", csv_bytes=data, scenario=scenario
        )
    except (MediaAnalysisError, ProviderUnavailable) as exc:
        return _redirect(patient_id, "vitais", str(exc))
    return _redirect(patient_id, "vitais")
