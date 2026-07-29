"""Testes de persistência — o estado precisa sobreviver ao processo.

O MVP guardava pacientes num `dict` de módulo e o event store em `:memory:`.
Consequência: restart apagava o prontuário e a auditoria, e duas réplicas no
Container Apps não se viam (paciente criado numa dava 404 na outra).

Aqui, criar um `AnalysisService` novo simula exatamente esse cenário: outro
processo/réplica lendo o mesmo `DATABASE_URL`.
"""

from __future__ import annotations

import numpy as np
import pytest

from health_buddy.store.repository import PatientRepository, pack_arrays, unpack_arrays
from health_buddy.webapp.services import AnalysisService, REGISTRY


@pytest.fixture()
def other_replica() -> AnalysisService:
    """Segunda instância do serviço — mesmo banco, estado de processo distinto."""
    return AnalysisService()


def test_patient_is_visible_from_another_replica(other_replica):
    rec = REGISTRY.create_patient(name="Persistente Silva", age=70, sex="F", record_number="PRT-1")
    seen = other_replica.get_patient(rec.id)
    assert seen is not None
    assert seen.name == "Persistente Silva"
    assert seen.record_number == "PRT-1"


def test_analysis_and_arrays_survive_in_another_replica(other_replica):
    rec = REGISTRY.create_patient(name="Com Análise", age=55, sex="M")
    run = REGISTRY.analyze_video(rec.id, source_kind="example", severity="moderado")

    seen = other_replica.get_patient(rec.id)
    stored = seen.runs["video"]
    assert stored.id == run.id
    assert stored.ai_analysis == run.ai_analysis
    assert stored.view["kpis"]["reps"] == run.view["kpis"]["reps"]
    # Os landmarks precisam voltar: são o insumo da fusão multimodal.
    assert stored.arrays["landmarks"].shape == run.arrays["landmarks"].shape


def test_fusion_result_is_persisted_and_readable_elsewhere(other_replica):
    rec = REGISTRY.create_patient(name="Fusão Persistida", age=66, sex="F")
    REGISTRY.analyze_vitals(rec.id, source_kind="example", scenario="deterioracao")
    REGISTRY.analyze_audio(rec.id, source_kind="example", scenario="altered")

    payload = REGISTRY.fuse(rec.id)
    assert payload is not None and payload["risk"] is not None

    from_other = other_replica.get_fusion(rec.id)
    assert from_other["band"] == payload["band"]
    assert from_other["risk"]["score"] == payload["risk"]["score"]


def test_new_analysis_invalidates_previous_fusion(other_replica):
    rec = REGISTRY.create_patient(name="Refusão", age=48, sex="M")
    REGISTRY.analyze_vitals(rec.id, source_kind="example", scenario="deterioracao")
    REGISTRY.analyze_audio(rec.id, source_kind="example", scenario="altered")
    REGISTRY.fuse(rec.id)
    assert other_replica.get_fusion(rec.id) is not None

    REGISTRY.analyze_audio(rec.id, source_kind="example", scenario="normal")
    assert other_replica.get_fusion(rec.id) is None, "fusão velha não descreve mais o caso"


def test_delete_removes_runs_but_keeps_audit_referenceable(other_replica):
    rec = REGISTRY.create_patient(name="Para Excluir", age=80, sex="F")
    REGISTRY.analyze_vitals(rec.id, source_kind="example", scenario="estavel")
    assert REGISTRY.delete_patient(rec.id) is True
    assert other_replica.get_patient(rec.id) is None
    # A trilha de auditoria continua consultável (exigência clínica).
    assert any(e["action"] == "paciente_excluido" for e in REGISTRY.audit.history(rec.id))


def test_patient_ids_are_unique_under_concurrent_creation():
    """IDs `P-000N` eram gerados por contador de processo — colidiam entre réplicas."""
    repo_a, repo_b = PatientRepository(), PatientRepository()
    ids = {repo_a.create_patient(name=f"A{i}", age=None, sex="—").id for i in range(5)}
    ids |= {repo_b.create_patient(name=f"B{i}", age=None, sex="—").id for i in range(5)}
    assert len(ids) == 10


def test_history_is_capped_so_blobs_do_not_grow_forever(monkeypatch):
    """Teto do histórico: sem ele, os blobs de waveform/landmarks crescem sem limite.

    Exercitado no nível do repositório — rodar o pipeline de vitais dezenas de
    vezes custaria minutos por causa do warm-up do HalfSpaceTrees, sem testar
    nada além do que já é coberto em outro lugar.
    """
    from health_buddy.store import repository as repo_mod

    monkeypatch.setattr(repo_mod, "_HISTORY_LIMIT", 3)
    repo = PatientRepository()
    rec = repo.create_patient(name="Muitas Análises", age=60, sex="M")
    for i in range(8):
        repo.save_run(
            rec.id, modality="vital", title=f"corrida {i}", subtitle="", source_kind="example",
            demo=True, engine="teste", events=[], ai_analysis="", view={"i": i},
            provenance={}, arrays={"waveform": np.zeros(64, dtype=np.float32)},
        )
    history = repo.get_patient(rec.id).history
    assert len(history) == 3
    assert history[0].view["i"] == 7, "as análises mantidas têm de ser as mais recentes"


def test_array_roundtrip_preserves_values():
    arrays = {"waveform": np.linspace(-1, 1, 512, dtype=np.float32)}
    restored = unpack_arrays(pack_arrays(arrays))
    assert np.allclose(restored["waveform"], arrays["waveform"])
    assert unpack_arrays(pack_arrays(None)) == {}
