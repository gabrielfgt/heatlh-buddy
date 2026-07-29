"""Decodificação de áudio enviado/gravado para waveform NumPy (sem ffmpeg).

O gravador do navegador entrega PCM WAV (16 kHz mono) — decodável só com scipy
(dependência de núcleo), sem libs pesadas. Uploads em WAV também são aceitos aqui.
Formatos comprimidos (mp3/webm/m4a) precisam do extra [audio] (librosa) e são
tratados no chamador (transcrição segue via provedor de nuvem; biomarcadores exigem
a waveform).
"""

from __future__ import annotations

import io

import numpy as np

from health_buddy.errors import UnsupportedMedia

TARGET_SR = 16000

# Nome histórico mantido para compatibilidade; a hierarquia real vive em errors.py.
UnsupportedAudio = UnsupportedMedia


def is_wav(data: bytes) -> bool:
    return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE"


def decode_wav_bytes(data: bytes, target_sr: int = TARGET_SR) -> tuple[np.ndarray, int]:
    """Decodifica WAV PCM em bytes → (waveform float32 mono em [-1, 1], sr)."""
    from scipy.io import wavfile  # scipy é dependência de núcleo

    if not is_wav(data):
        raise UnsupportedMedia("O conteúdo enviado não é um WAV PCM.")
    sr, samples = wavfile.read(io.BytesIO(data))
    wave = _to_float_mono(np.asarray(samples))
    if target_sr and sr != target_sr:
        wave = _resample_linear(wave, sr, target_sr)
        sr = target_sr
    return wave.astype(np.float32), sr


def decode_upload(data: bytes, filename: str, target_sr: int = TARGET_SR) -> tuple[np.ndarray, int]:
    """Decodifica um upload. WAV via scipy; comprimidos via librosa se instalado."""
    if is_wav(data):
        return decode_wav_bytes(data, target_sr)
    try:  # pragma: no cover - depende do extra [audio]
        import librosa

        wave, sr = librosa.load(io.BytesIO(data), sr=target_sr, mono=True)
        return np.asarray(wave, dtype=np.float32), int(sr)
    except Exception as exc:  # qualquer falha de codec vira erro claro
        raise UnsupportedMedia(
            f"Não foi possível decodificar '{filename}' neste ambiente.",
            remediation=(
                "Envie WAV PCM (sempre suportado) ou instale os codecs: "
                'pip install "health-buddy[audio]"'
            ),
        ) from exc


def _to_float_mono(samples: np.ndarray) -> np.ndarray:
    if samples.ndim > 1:  # estéreo → mono
        samples = samples.mean(axis=1)
    kind = samples.dtype.kind
    if kind == "i":
        scale = float(np.iinfo(samples.dtype).max)
        return samples.astype(np.float64) / scale
    if kind == "u":  # PCM unsigned (8-bit): centraliza em 0
        info = np.iinfo(samples.dtype)
        mid = (info.max + 1) / 2.0
        return (samples.astype(np.float64) - mid) / mid
    return samples.astype(np.float64)  # já é float


def _resample_linear(wave: np.ndarray, sr: int, target_sr: int) -> np.ndarray:
    if wave.size == 0 or sr == target_sr:
        return wave
    duration = wave.size / sr
    n_out = max(1, int(round(duration * target_sr)))
    x_old = np.linspace(0.0, duration, num=wave.size, endpoint=False)
    x_new = np.linspace(0.0, duration, num=n_out, endpoint=False)
    return np.interp(x_new, x_old, wave)
