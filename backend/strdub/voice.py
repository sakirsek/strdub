"""Speech / background separation (Demucs) and speaker diarization (ECAPA voiceprints).

For each speech window:
  1) Demucs splits the audio into "speech" and "background" (music, ambience).
  2) A voiceprint (a 192-dimensional vector) is taken from each sentence's clean speech.
  3) The voiceprint is compared with the speakers seen so far in the video; if none is similar
     enough, a new speaker starts (online clustering).
  4) A 6-12 s reference recording is collected from each speaker's clean speech; XTTS clones the
     person's voice from it.
"""

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

SEP_SR = 44100
EMB_SR = 16000
REF_SR = 24000
MIN_EMB = 0.8        # a shorter sentence's voiceprint is unreliable: it goes to the previous speaker
REF_UNIT = (1.5, 12.0)
REF_PURE = 0.55      # only sentences at least this similar to the speaker go into the reference
REF_READY = 4.0      # a speaker with this much clean reference speaks in their own voice (a 2 s clone is bad)
REF_LOCK = 9.0       # the reference is frozen at this length
REF_DR_MIN = 15.0    # minimum dynamic range (dB) of a reference piece: noisy or echoing pieces are skipped
REF_BG_MAX = 0.7     # a piece whose background / speech level is above this (music, crowd) is skipped
# Gender from pitch; no decision in between (an excited man, a woman with a deep voice).
FEMALE_HZ = 185.0    # mean pitch above this: female voice
MALE_HZ = 160.0      # below this: male voice
F0_MIN_FRAMES = 40   # voiced frames needed for a gender guess (~0.6 s)
NEAR_SIM = 0.3       # a speaker without enough reference may borrow a ready clone this similar
STUDIO_PEER_N = 3    # sentences a speaker needs for a studio voice of their own (fewer: a fragment, shares the main one)
MAX_SPEAKERS = 12

# Clean built-in XTTS voices for speakers without enough reference, assigned in turn by speaker number.
# Measured on 2026-12-05 in Turkish: no errors, few pauses, natural pace (13-16 characters/s).
STUDIO = {
    "f": ["Tammie Ema", "Brenda Stern", "Nova Hogarth", "Daisy Studious", "Sofia Hellen", "Alison Dietlinde"],
    "m": ["Aaron Dreschner", "Ludvig Milivoj", "Craig Gutsy", "Abrahan Mack", "Torcull Diarmuid", "Viktor Eka"],
}


@dataclass
class Speaker:
    id: int
    centroid: list[float]
    n: int = 1
    ref_dur: float = 0.0
    locked: bool = False
    f0: float = 0.0      # mean pitch (Hz), 0 = unknown
    f0_n: int = 0        # voiced frames behind the pitch (1 frame = 16 ms)

    def add_f0(self, hz: float, n: int = 1) -> None:
        """Adds a sentence's pitch to the mean, weighted by its voiced frames: short, noisy sentences
        must not outweigh long, clear ones."""
        if hz > 0 and n > 0:
            self.f0 = (self.f0 * self.f0_n + hz * n) / (self.f0_n + n)
            self.f0_n += n

    def gender(self) -> str | None:
        """'f' | 'm' | None (unknown or undecided)"""
        if not self.f0 or self.f0_n < F0_MIN_FRAMES:
            return None
        return "f" if self.f0 >= FEMALE_HZ else "m" if self.f0 <= MALE_HZ else None

    def unit(self) -> np.ndarray:
        c = np.asarray(self.centroid, dtype=np.float32)
        return c / max(1e-6, float(np.linalg.norm(c)))


@dataclass
class Separated:
    t0: float               # where this piece starts in the video (s)
    vocals: np.ndarray      # mono, SEP_SR
    bg: np.ndarray          # (2, n) stereo, SEP_SR
    extra: dict = field(default_factory=dict)

    def span(self, start: float, dur: float, which: str = "bg") -> np.ndarray:
        """Returns [start, start+dur]; whatever lies outside the piece is silence."""
        x = self.bg if which == "bg" else self.vocals
        n = int(round(dur * SEP_SR))
        a = int(round((start - self.t0) * SEP_SR))
        shape = (x.shape[0], n) if x.ndim == 2 else (n,)
        out = np.zeros(shape, dtype=np.float32)
        lo, hi = max(0, a), min(x.shape[-1], a + n)
        if hi > lo:
            out[..., lo - a:hi - a] = x[..., lo:hi]
        return out


class Separator:
    def __init__(self, device: str = "cuda", model: str = "htdemucs"):
        import torch
        from demucs.pretrained import get_model

        self.torch = torch
        self.device = device
        self.model = get_model(model).to(device).eval()
        assert self.model.samplerate == SEP_SR
        self.vi = self.model.sources.index("vocals")

    def __call__(self, stereo: np.ndarray, t0: float) -> Separated:
        from demucs.apply import apply_model

        torch = self.torch
        mix = torch.from_numpy(np.ascontiguousarray(stereo, dtype=np.float32)).to(self.device)
        ref = mix.mean(0)
        m, s = ref.mean(), ref.std() + 1e-8
        with torch.inference_mode():
            out = apply_model(self.model, ((mix - m) / s)[None], split=True, overlap=0.1,
                              device=self.device, progress=False)[0]
        voc = out[self.vi] * s + m
        bg = mix - voc  # everything but speech: added back together it is exactly the original
        res = Separated(t0=t0, vocals=voc.mean(0).cpu().numpy(), bg=bg.cpu().numpy())
        del out, voc, bg, mix
        # Do not keep separation's scratch memory (~0.5 GB) cached: the GPU is shared with Whisper and the LLM.
        torch.cuda.empty_cache()
        return res


class SpeakerEncoder:
    def __init__(self, model_dir: Path, device: str = "cuda"):
        import torch
        from speechbrain.inference.speaker import EncoderClassifier
        from speechbrain.utils.fetching import LocalStrategy

        self.torch = torch
        self.device = device
        self.enc = EncoderClassifier.from_hparams(
            source=str(model_dir), savedir=str(model_dir),
            run_opts={"device": "cuda:0" if device == "cuda" else device},
            local_strategy=LocalStrategy.NO_LINK)

    def embed(self, x: np.ndarray, sr: int) -> np.ndarray:
        import torchaudio.functional as AF

        torch = self.torch
        w = torch.from_numpy(np.ascontiguousarray(x, dtype=np.float32))
        if sr != EMB_SR:
            w = AF.resample(w, sr, EMB_SR)
        with torch.inference_mode():
            e = self.enc.encode_batch(w[None].to(self.device)).squeeze()
        e = e.float().cpu().numpy()
        return e / max(1e-6, float(np.linalg.norm(e)))


def frame_rms(x: np.ndarray, sr: int, hop: float = 0.02) -> np.ndarray:
    n = int(sr * hop)
    m = x.size // n
    if m == 0:
        return np.zeros(0, np.float32)
    return np.sqrt(np.mean(x[: m * n].reshape(m, n) ** 2, axis=1)) + 1e-7


def active_rms(x: np.ndarray, sr: int) -> float:
    """The level of the spoken moments only (silence must not pull the mean down)."""
    e = frame_rms(x, sr)
    if e.size == 0:
        return 0.0
    act = e[e >= 0.15 * e.max()]
    return float(np.sqrt(np.mean(act ** 2)))


def dynamic_range(x: np.ndarray, sr: int) -> float:
    e = frame_rms(x, sr)
    if e.size < 5:
        return 0.0
    return float(20 * np.log10(np.percentile(e, 90) / np.percentile(e, 10)))


def pitch(x: np.ndarray, sr: int) -> tuple[float, int]:
    """(median pitch of the speech in Hz, voiced frames); (0, 0) if it cannot be measured.
    pYIN tells voiced frames apart, so music, breath and noise are not taken for pitch (yin measured
    those too and could put a male voice at 260 Hz)."""
    import librosa

    y = resample(x, sr, 16000)
    if y.size < 16000 * 0.3:
        return 0.0, 0
    f0, voiced, _ = librosa.pyin(y, fmin=65, fmax=400, sr=16000, frame_length=1024, hop_length=256)
    f = f0[voiced & np.isfinite(f0)]
    if f.size < 5:
        return 0.0, 0
    return float(np.median(f)), int(f.size)


def resample(x: np.ndarray, sr: int, to: int) -> np.ndarray:
    if sr == to or x.size == 0:
        return x.astype(np.float32)
    import torch
    import torchaudio.functional as AF

    return AF.resample(torch.from_numpy(np.ascontiguousarray(x, dtype=np.float32)), sr, to).numpy()


def assign(speakers: list[Speaker], emb: np.ndarray, threshold: float) -> tuple[Speaker, float]:
    """Links a voiceprint to the most similar speaker or starts a new one. Returns (speaker, similarity)."""
    best, sim = None, -1.0
    for s in speakers:
        v = float(s.unit() @ emb)
        if v > sim:
            best, sim = s, v
    if best is None or (sim < threshold and len(speakers) < MAX_SPEAKERS):
        sp = Speaker(id=len(speakers), centroid=emb.astype(float).tolist())
        speakers.append(sp)
        return sp, 1.0
    best.centroid = (np.asarray(best.centroid) + emb).tolist()
    best.n += 1
    return best, sim
