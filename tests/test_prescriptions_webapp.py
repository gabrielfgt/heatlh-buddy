"""Prescrições como modalidade de verdade — o requisito "evolução de prescrições".

O nó `prescription_analyzer` sempre existiu no grafo lendo `bundle["prescriptions"]`,
e nada na webapp escrevia essa chave: o requisito estava no diagrama, não no produto.

O foco dos testes é o que o extrator NÃO entende. Um parser que descarta linhas em
silêncio devolve "nenhuma anomalia" e a tela lê como "prescrição segura" — mesma
classe de falha que fabricar dado.
"""

from __future__ import annotations

import pytest

from health_buddy.errors import MediaAnalysisError
from health_buddy.prescriptions.nlp import parse_prescription_history
from health_buddy.webapp.services import AnalysisService

_HISTORICO = """\
2026-07-01 losartana 50mg 1x/dia
2026-07-01 dipirona 500mg 6/6h
2026-07-03 furosemida 40mg 1x/dia
2026-07-05 furosemida 120mg 1x/dia
2026-07-05 varfarina 5mg 1x/dia
"""


@pytest.fixture
def svc() -> AnalysisService:
    return AnalysisService()


@pytest.fixture
def paciente(svc: AnalysisService) -> str:
    return svc.create_patient(name="Rita Prescrição", age=71, sex="F", reason="ICC").id


# ------------------------------------------------------------------- extração
def test_extrai_linha_do_tempo_com_datas_e_ordena():
    parsed = parse_prescription_history(_HISTORICO, "p")
    assert [rx.drug for rx in parsed.items] == [
        "losartana", "dipirona", "furosemida", "furosemida", "varfarina",
    ]
    assert parsed.items[0].timestamp.date().isoformat() == "2026-07-01"
    assert parsed.items[2].dose_mg == 40 and parsed.items[3].dose_mg == 120
    assert parsed.unparsed == []


def test_ordem_cronologica_vence_a_ordem_do_texto():
    fora_de_ordem = "2026-07-09 furosemida 120mg 1x/dia\n2026-07-01 furosemida 40mg 1x/dia\n"
    doses = [rx.dose_mg for rx in parse_prescription_history(fora_de_ordem, "p").items]
    assert doses == [40, 120]  # senão o "salto de dose" apareceria invertido


def test_sem_data_vale_a_ordem_das_linhas():
    parsed = parse_prescription_history("furosemida 40mg 1x/dia\nfurosemida 120mg 1x/dia\n", "p")
    assert [rx.dose_mg for rx in parsed.items] == [40, 120]


def test_frequencia_com_espacos_ainda_multiplica_a_dose_diaria():
    parsed = parse_prescription_history("dipirona 500 mg 6/6h", "p")
    assert parsed.items[0].daily_mg() == 2000


def test_linha_nao_reconhecida_e_reportada_nao_descartada():
    texto = "losartana 50mg 1x/dia\nsuco de laranja 200ml\nenalapril 10mg 1x/dia\n"
    parsed = parse_prescription_history(texto, "p")
    assert [rx.drug for rx in parsed.items] == ["losartana"]
    # As duas outras linhas têm de aparecer: enalapril está fora do léxico do MVP.
    assert len(parsed.unparsed) == 2
    assert any("enalapril" in line for line in parsed.unparsed)


def test_vocabulario_inclui_farmacos_conhecidos_pelas_regras():
    """Um fármaco com teto em `rules` não pode ser invisível para a regra dele."""
    parsed = parse_prescription_history("metformina 850mg 3x/dia", "p")
    assert [rx.drug for rx in parsed.items] == ["metformina"]


def test_dose_em_ml_nao_e_convertida_em_mg_por_chute():
    parsed = parse_prescription_history("dipirona 20ml 6/6h", "p")
    assert parsed.items[0].dose_mg == 0.0  # sem concentração não se inventa massa
    assert parsed.notes and "mL sem concentração" in parsed.notes[0]


# ------------------------------------------------------------------- serviço
def test_texto_real_gera_anomalias_medidas(svc, paciente):
    run = svc.analyze_prescriptions(paciente, source_kind="texto", text=_HISTORICO)

    assert run.demo is False
    assert run.modality == "prescription"
    tipos = {e.event_type for e in run.events}
    assert "salto_de_dose" in tipos  # furosemida 40 → 120 mg
    assert "interacao_grave" in tipos  # varfarina + dipirona
    assert "texto enviado" in run.provenance["prescrições"]
    assert len(run.view["history"]) == 5


def test_texto_vazio_e_recusado(svc, paciente):
    with pytest.raises(MediaAnalysisError) as exc:
        svc.analyze_prescriptions(paciente, source_kind="texto", text="   ")
    assert "Nenhuma prescrição recebida" in str(exc.value)


def test_texto_sem_farmaco_reconhecido_e_recusado_nao_substituido(svc, paciente):
    with pytest.raises(MediaAnalysisError) as exc:
        svc.analyze_prescriptions(paciente, source_kind="texto", text="paracetamol 750mg 8/8h")
    msg = str(exc.value)
    assert "não substitui a prescrição do paciente" in msg
    assert svc.get_patient(paciente).runs.get("prescription") is None


def test_linhas_ilegiveis_viram_aviso_visivel(svc, paciente):
    texto = "losartana 50mg 1x/dia\ncaptopril 25mg 2x/dia\nvitamina D 2000UI\n"
    run = svc.analyze_prescriptions(paciente, source_kind="texto", text=texto)
    avisos = " ".join(run.view["warnings"])
    assert "não foram reconhecidas" in avisos and "vitamina" in avisos
    assert "não há conclusão sobre elas" in avisos
    # O que foi lido continua sendo analisado: dois anti-hipertensivos = duplicidade.
    assert "duplicidade_terapeutica" in {e.event_type for e in run.events}


def test_exemplo_sintetico_fica_marcado(svc, paciente):
    run = svc.analyze_prescriptions(paciente, source_kind="example", scenario="alterada")
    assert run.demo is True
    assert "SINTÉTICO" in run.provenance["prescrições"]


def test_exemplo_pode_ser_desligado(paciente):
    from health_buddy.config import Settings

    restrito = Settings(_env_file=None, database_url="sqlite+pysqlite:///:memory:",
                        allow_synthetic_examples=False, seed_demo_patients=False)
    with pytest.raises(MediaAnalysisError):
        AnalysisService(restrito).analyze_prescriptions(paciente, source_kind="example")


# --------------------------------------------------------------------- fusão
def test_prescricao_persistida_alimenta_o_no_do_grafo(svc, paciente):
    """A prova de que o nó deixou de ser código morto."""
    svc.analyze_prescriptions(paciente, source_kind="texto", text=_HISTORICO)
    svc.analyze_audio(paciente, source_kind="example", scenario="altered")

    fusion = svc.fuse(paciente)
    assert fusion is not None
    assert any(s.startswith("prescription") for s in fusion["sources"])
    # A contribuição por modalidade é o que mostra que os eventos entraram no escore.
    assert fusion["risk"]["contributions"].get("prescription", 0) > 0
    assert "prescription" in fusion["modalities"]
