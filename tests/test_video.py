"""Vídeo: cinemática, contagem de repetições e regras de desvio."""

from health_buddy.synthetic.pose import generate_exercise
from health_buddy.video.kinematics import joint_angle_series
from health_buddy.video.pipeline import analyze_landmarks
from health_buddy.video.rep_counter import count_reps
from health_buddy.video.zone_monitor import Detection, ROIMonitor


def test_rep_counting_and_rom_recovered():
    lm = generate_exercise("squat", n_reps=6, fps=15, rom=85, seed=1)
    series = joint_angle_series(lm, "left_knee")
    rep = count_reps(series, fps=15)
    assert rep.count == 6
    assert 75 <= rep.rom_mean <= 95  # ROM ~85


def test_normal_squat_no_rom_flag():
    lm = generate_exercise("squat", n_reps=6, fps=15, rom=90, asymmetry=0.0, seed=1)
    res = analyze_landmarks(lm, exercise="squat", patient_id="p")
    assert not any(e.event_type == "rom_reduzido" for e in res.events)


def test_bad_squat_flags_rom():
    lm = generate_exercise("squat", n_reps=6, fps=15, rom=45, asymmetry=0.4, tremor=0.005, seed=2)
    res = analyze_landmarks(lm, exercise="squat", patient_id="p")
    assert any(e.event_type == "rom_reduzido" for e in res.events)


def test_zone_monitor_geometry():
    roi = ROIMonitor([(0.4, 0.4), (0.6, 0.4), (0.6, 0.6), (0.4, 0.6)], "esteril")
    inside = roi.check([Detection("person", (0.5, 0.5, 0.55, 0.55))])
    outside = roi.check([Detection("bottle", (0.01, 0.01, 0.05, 0.05))])
    assert len(inside) == 1 and inside[0].event_type == "invasao_zona_critica"
    assert len(outside) == 0
