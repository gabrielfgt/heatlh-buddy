"""CRUD de pacientes + ficha (resumo) + fusão multimodal.

O paciente é a entidade central: cada análise de IA fica vinculada a ele e, com
duas ou mais modalidades, pode ser fundida num diagnóstico multimodal.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from health_buddy.errors import MediaAnalysisError, ProviderUnavailable
from health_buddy.webapp import charts
from health_buddy.webapp.deps import require_user
from health_buddy.webapp.security import User
from health_buddy.webapp.services import MOD_URL, MODALITIES, REGISTRY
from health_buddy.webapp.templating import render

router = APIRouter()


def _get(patient_id: str):
    rec = REGISTRY.get_patient(patient_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Paciente não encontrado")
    return rec


def _parse_age(raw: str) -> int | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return max(0, min(130, int(float(raw))))
    except ValueError:
        return None


# --------------------------------------------------------------------- lista
@router.get("/", include_in_schema=False)
def patients_list(request: Request, user: User = Depends(require_user)):
    rows = [
        {
            "rec": rec,
            "modalities": rec.modalities,
            "band": (rec.fusion or {}).get("band"),
            "n_analyses": len(rec.runs),
        }
        for rec in REGISTRY.list_patients()
    ]
    return render(request, "patients_list.html", rows=rows)


# --------------------------------------------------------------------- criar
@router.get("/pacientes/novo", include_in_schema=False)
def patient_new(request: Request, user: User = Depends(require_user)):
    return render(request, "patient_form.html", mode="new", rec=None)


@router.post("/pacientes", include_in_schema=False)
def patient_create(
    request: Request, name: str = Form(...), age: str = Form(default=""),
    sex: str = Form(default="—"), record_number: str = Form(default=""),
    reason: str = Form(default=""), user: User = Depends(require_user),
):
    rec = REGISTRY.create_patient(name=name, age=_parse_age(age), sex=sex,
                                  record_number=record_number, reason=reason)
    return RedirectResponse(f"/pacientes/{rec.id}", status_code=303)


# --------------------------------------------------------------------- editar
@router.get("/pacientes/{patient_id}/editar", include_in_schema=False)
def patient_edit(request: Request, patient_id: str, user: User = Depends(require_user)):
    return render(request, "patient_form.html", mode="edit", rec=_get(patient_id))


@router.post("/pacientes/{patient_id}/editar", include_in_schema=False)
def patient_update(
    request: Request, patient_id: str, name: str = Form(...), age: str = Form(default=""),
    sex: str = Form(default="—"), record_number: str = Form(default=""),
    reason: str = Form(default=""), user: User = Depends(require_user),
):
    _get(patient_id)
    REGISTRY.update_patient(patient_id, name=name.strip(), age=_parse_age(age), sex=sex,
                            record_number=record_number.strip(), reason=reason.strip())
    return RedirectResponse(f"/pacientes/{patient_id}", status_code=303)


@router.post("/pacientes/{patient_id}/excluir", include_in_schema=False)
def patient_delete(request: Request, patient_id: str, user: User = Depends(require_user)):
    REGISTRY.delete_patient(patient_id)
    return RedirectResponse("/", status_code=303)


# --------------------------------------------------------------------- ficha (resumo)
@router.get("/pacientes/{patient_id}", include_in_schema=False)
def patient_detail(request: Request, patient_id: str, user: User = Depends(require_user)):
    rec = _get(patient_id)
    cards = [
        {
            "modality": mod,
            "label": label,
            "url": f"/pacientes/{rec.id}/analise/{MOD_URL[mod]}",
            "run": rec.runs.get(mod),
        }
        for mod, label in MODALITIES.items()
    ]
    return render(
        request, "patient_resumo.html", rec=rec, active_tab="resumo",
        cards=cards, fusion_band=(rec.fusion or {}).get("band"),
    )


# --------------------------------------------------------------------- fusão
@router.get("/pacientes/{patient_id}/fusao", include_in_schema=False)
def patient_fusion(
    request: Request, patient_id: str, erro: str = "", user: User = Depends(require_user)
):
    rec = _get(patient_id)
    ctx: dict = {"rec": rec, "active_tab": "fusao", "fusion": None, "erro": erro}
    diag = rec.fusion
    if diag and diag.get("risk"):
        ctx["fusion"] = {
            **diag,
            "contrib_svg": charts.contribution_bars(diag["risk"].get("contributions", {})),
        }
    return render(request, "patient_fusao.html", **ctx)


@router.post("/pacientes/{patient_id}/fusao/run", include_in_schema=False)
def patient_fusion_run(request: Request, patient_id: str, user: User = Depends(require_user)):
    _get(patient_id)
    try:
        REGISTRY.fuse(patient_id, human_decision=None)
    except (MediaAnalysisError, ProviderUnavailable) as exc:
        from urllib.parse import quote

        return RedirectResponse(
            f"/pacientes/{patient_id}/fusao?erro={quote(str(exc))}", status_code=303
        )
    return RedirectResponse(f"/pacientes/{patient_id}/fusao", status_code=303)


@router.post("/pacientes/{patient_id}/fusao/decision", include_in_schema=False)
def patient_fusion_decision(
    request: Request, patient_id: str, decision: str = Form(...), reason: str = Form(default=""),
    user: User = Depends(require_user),
):
    _get(patient_id)
    REGISTRY.apply_decision(patient_id, decision, reason=reason or None)
    return RedirectResponse(f"/pacientes/{patient_id}/fusao", status_code=303)
