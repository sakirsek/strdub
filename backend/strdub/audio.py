"""Audio helpers: decoding, silence trimming, speeding up with the pitch kept, writing WAV and Opus."""

import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

# Without a console (the tray app), do not open a terminal window for every ffmpeg call.
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def decode(path: Path | str, sr: int = 16000, start: float = 0.0, duration: float | None = None,
           channels: int = 1, headers: dict | None = None) -> np.ndarray:
    """Decodes [start, start+duration] of an audio file to float32 PCM (ffmpeg).
    Returns (n,) for mono, (channels, n) otherwise. path may also be a stream URL (with headers).
    -ss comes before the input, so ffmpeg seeks quickly into the middle of the file / stream."""
    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error"]
    if headers:
        cmd += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in headers.items())]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    if duration is not None:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-i", str(path), "-f", "f32le", "-ac", str(channels), "-ar", str(sr), "pipe:1"]
    proc = subprocess.run(cmd, capture_output=True, check=True, creationflags=_NO_WINDOW)
    x = np.frombuffer(proc.stdout, dtype=np.float32)
    if channels == 1:
        return x.copy()
    return x[: x.size // channels * channels].reshape(-1, channels).T.copy()


def probe_duration(path: Path) -> float:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, creationflags=_NO_WINDOW,
    )
    try:
        return float(proc.stdout.strip())
    except ValueError:
        return 0.0


def trim(x: np.ndarray, sr: int, thresh_db: float = -40.0, pad: float = 0.03) -> np.ndarray:
    if x.size == 0:
        return x
    thr = 10 ** (thresh_db / 20) * max(float(np.max(np.abs(x))), 1e-6)
    idx = np.flatnonzero(np.abs(x) > thr)
    if idx.size == 0:
        return x[:0]
    p = int(pad * sr)
    return x[max(0, idx[0] - p): min(x.size, idx[-1] + p)]


def stretch(x: np.ndarray, sr: int, tempo: float) -> np.ndarray:
    """Speeds up with ffmpeg atempo without changing the pitch (tempo > 1 = shorter)."""
    if abs(tempo - 1.0) < 0.01 or x.size == 0:
        return x
    proc = subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "f32le", "-ar", str(sr), "-ac", "1", "-i", "pipe:0",
         "-filter:a", f"atempo={tempo:.4f}", "-f", "f32le", "-ar", str(sr), "-ac", "1", "pipe:1"],
        input=x.astype(np.float32).tobytes(), capture_output=True, check=True, creationflags=_NO_WINDOW,
    )
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()


def write_wav(path: Path, x: np.ndarray, sr: int) -> None:
    pcm = (np.clip(x, -1.0, 1.0) * 32767).astype(np.int16)
    tmp = path.with_suffix(".tmp")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    tmp.replace(path)


def squeeze_pauses(x: np.ndarray, sr: int, max_pause: float = 0.3, rel: float = 0.03) -> np.ndarray:
    """Shortens silences inside speech that are longer than max_pause to max_pause (XTTS sometimes
    pauses 1-2 s at a comma or an ellipsis: that makes fitting the time harder and forces needless speed-ups)."""
    hop = int(0.02 * sr)
    m = x.size // hop
    if m < 10:
        return x
    e = np.sqrt(np.mean(x[: m * hop].reshape(m, hop) ** 2, axis=1))
    quiet = e < rel * e.max()
    keep = np.ones(x.size, dtype=bool)
    half = int(max_pause / 2 * sr)
    i = 0
    while i < m:
        if not quiet[i]:
            i += 1
            continue
        j = i
        while j < m and quiet[j]:
            j += 1
        a, b = i * hop, j * hop
        if b - a > 2 * half:
            keep[a + half: b - half] = False
        i = j
    return x[keep] if not keep.all() else x


def fade(x: np.ndarray, sr: int, fade_in: float, fade_out: float) -> np.ndarray:
    """Applies a linear fade in and out (the last axis is time)."""
    n = x.shape[-1]
    a, b = min(n, int(fade_in * sr)), min(n, int(fade_out * sr))
    if a:
        x[..., :a] *= np.linspace(0.0, 1.0, a, dtype=np.float32)
    if b:
        x[..., n - b:] *= np.linspace(1.0, 0.0, b, dtype=np.float32)
    return x


def write_opus(path: Path, x: np.ndarray, sr: int, bitrate: str = "128k") -> None:
    """Writes the clip as Ogg/Opus: a tenth of the WAV's size, and browsers play it directly.
    x: mono (n,) or (channels, n)."""
    ch = 1 if x.ndim == 1 else x.shape[0]
    pcm = np.clip(x if x.ndim == 1 else x.T, -1.0, 1.0).astype(np.float32)
    tmp = path.with_suffix(".tmp")
    subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "f32le", "-ar", str(sr), "-ac", str(ch),
         "-i", "pipe:0", "-c:a", "libopus", "-b:a", bitrate, "-f", "ogg", str(tmp)],
        input=pcm.tobytes(), capture_output=True, check=True, creationflags=_NO_WINDOW,
    )
    tmp.replace(path)