"""Text-to-speech engines. Each one offers the same members:

    name: str               engine name, shown in /health and logs
    cheap: bool             synthesizing again is cheap (Piper yes; XTTS no, so it picks its speed up front)
    clones: bool            it can speak in a speaker's own voice
    languages: tuple[str]   the languages it speaks (ISO 639-1)
    synth(text, lang, speed=1.0, voice=None) -> (mono float32 audio, sample rate)

voice is a reference recording of the speaker (Path) or a built-in voice name (str); only cloning
engines use it. To add an engine, write a class with these members and add a factory to ENGINES.
"""

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

import numpy as np

log = logging.getLogger("strdub")

# The languages XTTS v2 speaks (its own codes; "zh-cn" is offered as "zh").
XTTS_LANGS = ("en", "es", "fr", "de", "it", "pt", "pl", "tr", "ru", "nl", "cs", "ar", "zh-cn", "hu", "ko", "ja", "hi")


class TTS(Protocol):
    name: str
    cheap: bool
    clones: bool
    languages: tuple[str, ...]

    def synth(self, text: str, lang: str, speed: float = 1.0,
              voice: Path | str | None = None) -> tuple[np.ndarray, int]: ...


def base_lang(code: str) -> str:
    return code.lower().split("-")[0]


def xtts_lang(code: str) -> str | None:
    code = code.lower()
    if base_lang(code) == "zh":
        return "zh-cn"
    return code if code in XTTS_LANGS else None


class PiperTTS:
    name = "piper"
    cheap = True
    clones = False

    def __init__(self, model_path: Path, base_speed: float = 1.0):
        from piper import PiperVoice

        if not model_path.exists():
            raise FileNotFoundError(f"No Piper voice at {model_path}. "
                                    "Download one with: uv run python -m strdub.download --lang <code>")
        self.voice = PiperVoice.load(model_path)
        self.voice_name = model_path.stem
        self.languages = (model_path.name.split("_")[0].lower(),)  # one voice, one language
        self.base_speed = base_speed
        self.sample_rate = self.voice.config.sample_rate

    def synth(self, text: str, lang: str, speed: float = 1.0,
              voice: Path | str | None = None) -> tuple[np.ndarray, int]:
        from piper import SynthesisConfig

        cfg = SynthesisConfig(length_scale=1.0 / (self.base_speed * speed))
        chunks = [c.audio_float_array for c in self.voice.synthesize(text, syn_config=cfg)]
        audio = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
        return audio.astype(np.float32), self.sample_rate


class XttsTTS:
    """Coqui XTTS v2: clones a speaker's voice from a few seconds of reference audio.
    License: Coqui Public Model License (non-commercial use only)."""

    name = "xtts"
    cheap = False
    clones = True
    languages = tuple("zh" if c == "zh-cn" else c for c in XTTS_LANGS)
    sample_rate = 24000
    DEFAULT_SPEAKER = "Aaron Dreschner"  # built-in studio voice used without a reference ("Damien Black" is too slow)

    def __init__(self, model_dir: Path, device: str = "cuda"):
        import torch
        from TTS.tts.configs.xtts_config import XttsConfig
        from TTS.tts.models.xtts import Xtts

        if not (model_dir / "model.pth").exists():
            raise FileNotFoundError(f"No XTTS model at {model_dir}. "
                                    "Download it with: uv run python -m strdub.download")
        self.torch = torch
        cfg = XttsConfig()
        cfg.load_json(str(model_dir / "config.json"))
        self.model = Xtts.init_from_config(cfg)
        self.model.load_checkpoint(cfg, checkpoint_dir=str(model_dir), use_deepspeed=False)
        self.model.to(device).eval()
        self._latents: dict[tuple[str, float], tuple] = {}
        self._default = None
        sm = getattr(self.model, "speaker_manager", None)
        if sm is not None and getattr(sm, "speakers", None):
            name = self.DEFAULT_SPEAKER if self.DEFAULT_SPEAKER in sm.speakers else next(iter(sm.speakers))
            d = sm.speakers[name]
            self._default = (d["gpt_cond_latent"].to(device), d["speaker_embedding"].to(device))

    def _cond(self, voice: Path | str | None):
        if isinstance(voice, str):  # built-in studio voice
            sm = self.model.speaker_manager
            d = sm.speakers.get(voice) if sm is not None else None
            if d is not None:
                dev = self._default[0].device if self._default is not None else "cpu"
                return d["gpt_cond_latent"].to(dev), d["speaker_embedding"].to(dev)
            voice = None
        if voice is None or not voice.exists():
            if self._default is None:
                raise RuntimeError("No reference voice for XTTS")
            return self._default
        key = (str(voice), voice.stat().st_mtime)
        lat = self._latents.get(key)
        if lat is None:
            if len(self._latents) > 32:
                self._latents.clear()
            lat = self._latents[key] = self.model.get_conditioning_latents(audio_path=[str(voice)])
        return lat

    def synth(self, text: str, lang: str, speed: float = 1.0,
              voice: Path | str | None = None) -> tuple[np.ndarray, int]:
        code = xtts_lang(lang)
        if code is None:
            raise ValueError(f"XTTS v2 does not speak '{lang}'")
        g, e = self._cond(voice)
        with self.torch.inference_mode():
            # A slightly low temperature: steadier, clearer pronunciation and fewer invented extra words.
            out = self.model.inference(text, code, g, e, speed=speed, enable_text_splitting=False,
                                       temperature=0.65)
        w = out["wav"]
        w = w.float().cpu().numpy() if hasattr(w, "cpu") else np.asarray(w)
        del out
        self.torch.cuda.empty_cache()  # hand the scratch memory back to the other models on the GPU
        return w.astype(np.float32), self.sample_rate


# engine name -> factory taking the config module
ENGINES: dict[str, Callable] = {
    "xtts": lambda c: XttsTTS(c.XTTS_DIR, c.TORCH_DEVICE),
    "piper": lambda c: PiperTTS(c.PIPER_VOICE, c.TTS_BASE_SPEED),
}
# the languages of the engines that are not tied to one voice file
ENGINE_LANGUAGES: dict[str, tuple[str, ...]] = {"xtts": XttsTTS.languages}


def languages(cfg, engine: "TTS | None" = None) -> list[str]:
    """The languages StrDub can dub into: those of the voice engine (the loaded one, or the configured one
    before it loads), plus every language with a Piper voice on disk (Piper reads those the engine lacks)."""
    own = engine.languages if engine is not None else ENGINE_LANGUAGES.get(cfg.TTS_ENGINE, ())
    return sorted(set(own) | set(cfg.piper_langs()))


def load(cfg) -> TTS:
    """The configured engine. If it cannot load, falls back to Piper (when a voice for the language exists)."""
    if cfg.TTS_ENGINE not in ENGINES:
        raise ValueError(f"Unknown tts engine '{cfg.TTS_ENGINE}': use one of {', '.join(ENGINES)}")
    if cfg.TTS_ENGINE != "piper":
        try:
            log.info("Loading %s...", cfg.TTS_ENGINE)
            return ENGINES[cfg.TTS_ENGINE](cfg)
        except Exception:
            if not cfg.PIPER_VOICE.exists():
                raise
            log.exception("%s could not load: falling back to Piper", cfg.TTS_ENGINE)
    log.info("Loading Piper (%s)...", cfg.PIPER_VOICE.name)
    return ENGINES["piper"](cfg)
