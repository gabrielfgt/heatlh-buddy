"""Testes da webapp — CRUD de pacientes + análises de IA vinculadas + fusão (mock)."""

import io
import struct

import numpy as np
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from health_buddy.synthetic.audio import generate_case  # noqa: E402
from health_buddy.webapp.main import app  # noqa: E402


def _client() -> TestClient:
    # `with` dispara o lifespan: cria o schema e roda a validação de subida.
    c = TestClient(app)
    c.__enter__()
    r = c.post("/login", data={"email": "medico@hospital.local", "password": "saude123"},
               follow_redirects=False)
    assert r.status_code == 303
    return c


def _new_patient(c, name="Paciente Teste") -> str:
    r = c.post("/pacientes", data={"name": name, "age": "70", "sex": "M"}, follow_redirects=False)
    assert r.status_code == 303
    return r.headers["location"].rsplit("/", 1)[-1]


def _wav_bytes(sr: int = 16000) -> bytes:
    wave = np.clip(generate_case("alterada", seed=3), -1, 1)
    pcm = (wave * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    buf.write(b"RIFF"); buf.write(struct.pack("<I", 36 + len(pcm))); buf.write(b"WAVE")
    buf.write(b"fmt "); buf.write(struct.pack("<IHHIIHH", 16, 1, 1, sr, sr * 2, 2, 16))
    buf.write(b"data"); buf.write(struct.pack("<I", len(pcm))); buf.write(pcm)
    return buf.getvalue()


# --------------------------------------------------------------------- sondas
def test_healthz_and_readyz():
    with TestClient(app) as c:
        assert c.get("/healthz").json()["status"] == "ok"
        ready = c.get("/readyz")
        assert ready.status_code == 200, ready.text
        body = ready.json()
        # A sonda também é autodiagnóstico: lista o que está degradado.
        assert body["database"]
        keys = {cap["key"] for cap in body["capabilities"]}
        assert {"database", "llm", "speech", "video_pose"} <= keys


# --------------------------------------------------------------------- auth
def test_login_page_ok():
    assert TestClient(app).get("/login").status_code == 200


def test_login_page_does_not_prefill_the_password():
    html = TestClient(app).get("/login").text
    assert 'type="password" name="password" required' in html


def test_protected_redirects_when_anonymous():
    r = TestClient(app).get("/", follow_redirects=False)
    assert r.status_code == 303 and "/login" in r.headers["location"]


def test_bad_credentials_rejected():
    r = TestClient(app).post("/login", data={"email": "medico@hospital.local", "password": "x"},
                             follow_redirects=False)
    assert r.status_code == 401


# --------------------------------------------------------------------- CRUD
def test_patient_list_renders():
    r = _client().get("/")
    assert r.status_code == 200 and "Pacientes" in r.text


def test_patient_new_form_and_create():
    c = _client()
    assert c.get("/pacientes/novo").status_code == 200
    pid = _new_patient(c, "Ana Nova")
    detail = c.get(f"/pacientes/{pid}")
    assert detail.status_code == 200 and "Ana Nova" in detail.text


def test_patient_edit_and_delete():
    c = _client()
    pid = _new_patient(c, "Editar Me")
    assert c.get(f"/pacientes/{pid}/editar").status_code == 200
    r = c.post(f"/pacientes/{pid}/editar", data={"name": "Editado", "age": "80", "sex": "F"},
               follow_redirects=False)
    assert r.status_code == 303 and "Editado" in c.get(f"/pacientes/{pid}").text
    assert c.post(f"/pacientes/{pid}/excluir", follow_redirects=False).status_code == 303
    assert c.get(f"/pacientes/{pid}").status_code == 404


def test_unknown_patient_404():
    assert _client().get("/pacientes/P-9999").status_code == 404


def test_invalid_modality_404():
    c = _client()
    pid = _new_patient(c)
    assert c.get(f"/pacientes/{pid}/analise/foobar").status_code == 404


# --------------------------------------------------------------------- análises vinculadas
def test_video_analysis_attached():
    c = _client()
    pid = _new_patient(c)
    r = c.post(f"/pacientes/{pid}/analise/video", data={"exercise": "squat", "severity": "acentuado"},
               follow_redirects=False)
    assert r.status_code == 303
    page = c.get(f"/pacientes/{pid}/analise/video")
    assert "Análise da IA" in page.text and "Ângulo articular" in page.text


def test_audio_example_and_recorded_wav():
    c = _client()
    pid = _new_patient(c)
    assert c.post(f"/pacientes/{pid}/analise/audio", data={"source_kind": "example", "scenario": "altered"},
                  follow_redirects=False).status_code == 303
    page = c.get(f"/pacientes/{pid}/analise/audio").text
    assert "Transcrição" in page
    assert "Dados sintéticos" in page, "exemplo tem de vir rotulado"

    r = c.post(f"/pacientes/{pid}/analise/audio",
               files={"file": ("consulta.wav", _wav_bytes(), "audio/wav")},
               data={"source_kind": "record", "scenario": "altered"}, follow_redirects=False)
    assert r.status_code == 303
    real = c.get(f"/pacientes/{pid}/analise/audio").text
    assert "Análise da IA" in real
    # WAV real e sem provedor de fala: a lacuna aparece, o rótulo de demo não.
    assert "Transcrição não realizada" in real
    assert "Dados sintéticos" not in real
    assert "Proveniência" in real


def test_undecodable_audio_upload_shows_an_error_not_a_fake_result():
    """Regressão do defeito mais grave: mp3 virava voz sintética exibida como real."""
    c = _client()
    pid = _new_patient(c)
    r = c.post(f"/pacientes/{pid}/analise/audio",
               files={"file": ("consulta.mp3", b"ID3\x03\x00\x00\x00" + b"\x00" * 4000, "audio/mpeg")},
               data={"source_kind": "upload", "scenario": "altered"}, follow_redirects=False)
    assert r.status_code == 303 and "erro=" in r.headers["location"]
    page = c.get(r.headers["location"]).text
    assert "WAV" in page  # a tela explica como resolver
    # E nenhum resultado é renderizado: sem cartão de análise, sem tabela de marcadores.
    assert "Análise da IA" not in page
    assert "<th>Marcador</th>" not in page


def test_video_upload_is_refused_when_pose_is_unavailable():
    from health_buddy.capabilities import report

    if report().is_ok("video_pose"):
        pytest.skip("MediaPipe instalado: o caminho real está disponível")
    c = _client()
    pid = _new_patient(c)
    r = c.post(f"/pacientes/{pid}/analise/video",
               files={"file": ("fisio.mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 4000, "video/mp4")},
               data={"exercise": "squat", "severity": "moderado"}, follow_redirects=False)
    assert r.status_code == 303 and "erro=" in r.headers["location"]
    assert "video" in c.get(r.headers["location"]).text


def test_vitals_csv_and_bad_csv():
    c = _client()
    pid = _new_patient(c)
    rows = ["timestamp,hr,spo2,resp_rate,sbp,temperature"]
    for i in range(40):
        d = i / 40.0
        rows.append(f"2026-01-01 08:{i:02d}:00,{72 + 40 * d:.0f},{98 - 10 * d:.0f},{16 + 10 * d:.0f},{122 - 25 * d:.0f},{36.7 + 1.5 * d:.1f}")
    csv = ("\n".join(rows)).encode()
    r = c.post(f"/pacientes/{pid}/analise/vitais", files={"file": ("v.csv", csv, "text/csv")},
               data={"scenario": "estavel"}, follow_redirects=False)
    assert r.status_code == 303 and "Análise da IA" in c.get(f"/pacientes/{pid}/analise/vitais").text
    bad = c.post(f"/pacientes/{pid}/analise/vitais", files={"file": ("bad.csv", b"foo,bar\n1,2", "text/csv")},
                 data={"scenario": "estavel"}, follow_redirects=False)
    assert "erro=" in bad.headers["location"]
    assert "coluna de sinal" in c.get(bad.headers["location"]).text


# --------------------------------------------------------------------- fusão multimodal + HITL
def test_multimodal_fusion_requires_two_and_flows():
    c = _client()
    pid = _new_patient(c, "Fusão Multi")
    # só uma modalidade → fusão indisponível
    c.post(f"/pacientes/{pid}/analise/vitais", data={"scenario": "deterioracao"})
    assert "hoje: 1/2" in c.get(f"/pacientes/{pid}/fusao").text
    # segunda modalidade → habilita
    c.post(f"/pacientes/{pid}/analise/audio", data={"source_kind": "example", "scenario": "altered"})
    assert c.post(f"/pacientes/{pid}/fusao/run", follow_redirects=False).status_code == 303
    fp = c.get(f"/pacientes/{pid}/fusao")
    assert fp.status_code == 200 and "Relatório clínico" in fp.text
    assert c.post(f"/pacientes/{pid}/fusao/decision", data={"decision": "approve"},
                  follow_redirects=False).status_code == 303
