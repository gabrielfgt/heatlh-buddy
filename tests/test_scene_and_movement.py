"""Detecção de objetos e padrões de movimentação — dois requisitos sem caminho vivo.

`ROIMonitor`/`detect_with_yolo` só apareciam em teste e `MovementMonitor` não tinha
nenhum chamador. Ao ligá-los surgiram dois bugs de unidade que são a mesma classe de
falha da fabricação de dado — um monitor que nunca dispara e um que dispara sempre
são ambos indistinguíveis de "nenhuma anomalia":

1. o YOLO devolve bbox em **pixels** e o `ROIMonitor` usa polígono **normalizado**;
2. o limiar de imobilidade default (1.0) foi pensado para contagem de eventos e
   marcaria todo vídeo como imóvel, porque o índice de landmarks vive nos centésimos.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from health_buddy.video.scene import analyze_detections
from health_buddy.video.zone_monitor import Detection, ROIMonitor, count_label, normalize_bbox
from health_buddy.vitals.movement import (
    LANDMARK_STILL_THRESHOLD,
    MovementMonitor,
    activity_from_landmarks,
    monitor_activity_series,
)

_TS = datetime(2026, 7, 28, 10, 0, tzinfo=timezone.utc)
_ROI = [(0.4, 0.4), (0.6, 0.4), (0.6, 0.6), (0.4, 0.6)]


def _person(x1, y1, x2, y2, conf=0.9) -> Detection:
    return Detection(label="person", bbox=(x1, y1, x2, y2), confidence=conf)


def _landmarks(n_frames: int, step: float) -> np.ndarray:
    """Pose que translada `step` (normalizado) por quadro, com visibilidade alta."""
    arr = np.zeros((n_frames, 33, 4), dtype=float)
    for t in range(n_frames):
        arr[t, :, 0] = 0.5 + t * step
        arr[t, :, 1] = 0.5
        arr[t, :, 3] = 0.9
    return arr


# ------------------------------------------------------------------- unidades
def test_bbox_em_pixels_normalizada_cai_dentro_da_roi():
    """O bug: 640×480 px contra polígono 0..1 nunca intersecta."""
    pixels = (320.0, 240.0, 384.0, 288.0)  # centro do quadro 640×480
    assert ROIMonitor(_ROI).check([Detection("person", pixels)]) == []

    normalizada = normalize_bbox(pixels, 640, 480)
    eventos = ROIMonitor(_ROI).check([Detection("person", normalizada)], patient_id="p")
    assert [e.event_type for e in eventos] == ["invasao_zona_critica"]


def test_normalize_bbox_com_dimensao_zero_nao_divide_por_zero():
    assert normalize_bbox((10, 10, 20, 20), 0, 0) == (10.0, 10.0, 20.0, 20.0)


def test_count_label_respeita_confianca_minima():
    dets = [_person(0, 0, 0.1, 0.1, conf=0.9), _person(0.2, 0.2, 0.3, 0.3, conf=0.2)]
    assert count_label(dets, "person", min_confidence=0.5) == 1


# ----------------------------------------------------------------------- cena
def test_dois_sujeitos_invalidam_a_medicao_de_pose():
    dois = [_person(0.1, 0.1, 0.3, 0.9), _person(0.6, 0.1, 0.8, 0.9)]
    report = analyze_detections([dois] * 4, patient_id="p", timestamp=_TS)

    assert report.max_persons == 2
    assert report.pose_measurement_suspect is True
    evento = next(e for e in report.events if e.event_type == "multiplos_sujeitos_no_quadro")
    assert "SUSPEITOS" in evento.explanation
    assert any("regrave com o paciente sozinho" in w for w in report.warnings)


def test_uma_pessoa_nao_gera_suspeita():
    um = [_person(0.1, 0.1, 0.3, 0.9)]
    report = analyze_detections([um] * 5, patient_id="p", timestamp=_TS)
    assert report.pose_measurement_suspect is False
    assert report.events == []


def test_aparicao_esporadica_de_segunda_pessoa_nao_invalida():
    """Alguém cruzando o quadro num único frame de dez não condena a sessão."""
    um = [_person(0.1, 0.1, 0.3, 0.9)]
    dois = [*um, _person(0.6, 0.1, 0.8, 0.9)]
    report = analyze_detections([um] * 9 + [dois], patient_id="p", timestamp=_TS)
    assert report.max_persons == 2
    assert report.pose_measurement_suspect is False


def test_objetos_coco_sao_contados_com_o_limite_declarado():
    frame = [_person(0.1, 0.1, 0.3, 0.9), Detection("chair", (0.7, 0.5, 0.9, 0.9), 0.8)]
    report = analyze_detections([frame, frame], patient_id="p", timestamp=_TS)
    assert report.objects == {"person": 2, "chair": 2}
    assert "classes COCO" in report.provenance
    assert "fine-tune" in report.provenance


def test_nenhuma_pessoa_detectada_vira_aviso():
    report = analyze_detections([[]], patient_id="p", timestamp=_TS)
    assert report.max_persons == 0
    assert any("Nenhuma pessoa detectada" in w for w in report.warnings)


def test_relatorio_nao_executado_nao_afirma_nada():
    from health_buddy.video.scene import SceneReport

    vazio = SceneReport()
    assert vazio.ran is False
    assert vazio.pose_measurement_suspect is False  # ausência de dado não é ausência de risco


def test_roi_dispara_quando_a_pessoa_entra_na_zona():
    dentro = [_person(0.45, 0.45, 0.55, 0.55)]
    report = analyze_detections([dentro], patient_id="p", timestamp=_TS, roi=_ROI, roi_name="leito")
    assert any(e.event_type == "invasao_zona_critica" for e in report.events)


# ---------------------------------------------------------------- movimentação
def test_indice_de_atividade_e_medido_em_fracao_de_quadro_por_segundo():
    # 0.01 por quadro a 10 fps = 0.1 de quadro por segundo.
    serie = activity_from_landmarks(_landmarks(40, 0.01), fps=10.0, window_s=1.0)
    assert serie.size > 0
    assert np.allclose(serie, 0.1, atol=1e-6)


def test_pose_parada_fica_abaixo_do_limiar_de_imobilidade():
    serie = activity_from_landmarks(_landmarks(40, 0.0), fps=10.0, window_s=1.0)
    assert float(serie.max()) < LANDMARK_STILL_THRESHOLD


def test_o_limiar_antigo_marcaria_movimento_real_como_imobilidade():
    """Por que a unidade tem de ser explícita: 1.0 condena qualquer vídeo."""
    serie = activity_from_landmarks(_landmarks(40, 0.02), fps=10.0, window_s=1.0)
    assert float(serie.mean()) > LANDMARK_STILL_THRESHOLD  # é movimento de verdade
    assert float(serie.mean()) < 1.0  # e ainda assim ficaria "imóvel" no limiar antigo


def test_landmark_invisivel_nao_conta_como_parado():
    arr = _landmarks(20, 0.02)
    arr[:, 10:, 3] = 0.1  # a maioria dos pontos fica invisível
    serie = activity_from_landmarks(arr, fps=10.0, window_s=1.0)
    # O deslocamento medido vem só dos pontos visíveis, não é diluído por zeros.
    assert np.allclose(serie, 0.2, atol=1e-6)


def test_serie_curta_demais_nao_estoura():
    assert activity_from_landmarks(_landmarks(1, 0.1)).size == 0
    assert activity_from_landmarks(np.zeros((0, 33, 4))).size == 0


def test_imobilidade_prolongada_com_contexto_de_sessao():
    eventos = monitor_activity_series(
        [0.0] * 8, "p", base_timestamp=_TS, step=timedelta(seconds=2),
        threshold=LANDMARK_STILL_THRESHOLD, unit="fração de quadro/s",
        context="sessão", immobility_windows=5,
    )
    imob = [e for e in eventos if e.event_type == "imobilidade_prolongada"]
    assert len(imob) == 1  # dispara uma vez, ao cruzar o limite
    assert "interrupção do exercício" in imob[0].explanation
    assert imob[0].metrics["unit"] == "fração de quadro/s"


def test_contexto_de_internacao_mantem_o_texto_original():
    eventos = monitor_activity_series(
        [0.0] * 6, "p", base_timestamp=_TS, step=timedelta(minutes=1),
        threshold=1.0, unit="eventos/janela", context="internação",
    )
    imob = next(e for e in eventos if e.event_type == "imobilidade_prolongada")
    assert "risco de queda" in imob.explanation


def test_agitacao_anomala_usa_baseline_individual():
    monitor = MovementMonitor("p", immobility_threshold=1.0, immobility_windows=99)
    for i in range(12):
        monitor.update(_TS + timedelta(minutes=i), 5.0)
    eventos = monitor.update(_TS + timedelta(minutes=13), 60.0)
    assert [e.event_type for e in eventos] == ["agitacao_anomala"]


def test_valores_ausentes_na_serie_sao_ignorados():
    eventos = monitor_activity_series(
        [None, None, None], "p", base_timestamp=_TS, step=timedelta(minutes=1),
        threshold=1.0, unit="eventos/janela", context="internação",
    )
    assert eventos == []


# --------------------------------------------------------- integração no CSV
def test_coluna_activity_do_csv_gera_evento_de_movimentacao():
    from health_buddy.webapp.services import AnalysisService

    svc = AnalysisService()
    pid = svc.create_patient(name="Ana Movimento", age=80, sex="F", reason="pós-AVC").id
    linhas = ["timestamp,hr,spo2,resp_rate,activity"]
    linhas += [f"2026-07-01 08:{i:02d}:00,72,97,16,0" for i in range(12)]
    run = svc.analyze_vitals(pid, source_kind="csv", csv_bytes="\n".join(linhas).encode())

    assert "imobilidade_prolongada" in {e.event_type for e in run.events}
    assert "coluna 'activity'" in run.provenance["movimentação"]


def test_csv_sem_activity_nao_inventa_movimentacao():
    from health_buddy.webapp.services import AnalysisService

    svc = AnalysisService()
    pid = svc.create_patient(name="Bruno Sem Sensor", age=60, sex="M", reason="DPOC").id
    linhas = ["timestamp,hr,spo2,resp_rate"]
    linhas += [f"2026-07-01 08:{i:02d}:00,72,97,16" for i in range(12)]
    run = svc.analyze_vitals(pid, source_kind="csv", csv_bytes="\n".join(linhas).encode())

    assert "movimentação" not in run.provenance
    assert "imobilidade_prolongada" not in {e.event_type for e in run.events}


@pytest.mark.parametrize("cabecalho", ["atividade", "movement", "movimento"])
def test_aliases_da_coluna_de_atividade(cabecalho):
    from health_buddy.webapp.services import AnalysisService

    svc = AnalysisService()
    pid = svc.create_patient(name=f"Alias {cabecalho}", age=70, sex="F", reason="—").id
    linhas = [f"timestamp,hr,spo2,{cabecalho}"]
    linhas += [f"2026-07-01 08:{i:02d}:00,72,97,0" for i in range(12)]
    run = svc.analyze_vitals(pid, source_kind="csv", csv_bytes="\n".join(linhas).encode())
    assert "movimentação" in run.provenance
