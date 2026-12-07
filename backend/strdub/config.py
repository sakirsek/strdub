"""StrDub settings.

Read in this order, later wins:

1. the defaults below;
2. ``backend/config.toml`` (copy ``config.example.toml`` to start one);
3. environment variables named ``STRDUB_<KEY>``, e.g. ``STRDUB_TARGET_LANG=de``.

The server reads them once at start: restart it after a change.
This module uses only the standard library, so the native host can import it without loading any model.
"""

import os
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # backend/
CONFIG_FILE = Path(os.getenv("STRDUB_CONFIG", ROOT / "config.toml"))
EXAMPLE_FILE = ROOT / "config.example.toml"
MODELS_DIR = ROOT / "models"

# Set when config.toml exists but cannot be read; the server reports it instead of starting with surprises.
FILE_ERROR: str | None = None


def _load_file(path: Path) -> dict:
    global FILE_ERROR
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, tomllib.TOMLDecodeError) as e:
        FILE_ERROR = f"{path.name}: {e}"
        return {}
    tables = [k for k, v in data.items() if isinstance(v, dict)]
    if tables:
        # Keys are flat (target_lang = "de"); a [table] header would swallow every key after it.
        FILE_ERROR = f"{path.name}: unexpected [{tables[0]}] section, keys must not be under a section header"
    return data


_FILE = _load_file(CONFIG_FILE)


def _raw(key: str, default):
    env = os.getenv("STRDUB_" + key.upper())
    return env if env is not None else _FILE.get(key, default)


def _str(key: str, default: str) -> str:
    return str(_raw(key, default)).strip()


def _float(key: str, default: float) -> float:
    return float(_raw(key, default))


def _int(key: str, default: int) -> int:
    return int(_raw(key, default))


def _bool(key: str, default: bool) -> bool:
    v = _raw(key, default)
    return v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on")


def _path(key: str, default: Path) -> Path:
    p = Path(os.path.expandvars(os.path.expanduser(str(_raw(key, default)))))
    return p if p.is_absolute() else ROOT / p


# ---- languages ----
# The language to dub into (ISO 639-1 code, e.g. "tr", "de", "es", "ja").
TARGET_LANG = _str("target_lang", "tr").lower()
# The videos' language: "auto" lets Whisper detect it per video; set e.g. "en" to skip detection.
SOURCE_LANG = _str("source_lang", "auto").lower()

# ---- speech recognition (faster-whisper) ----
# Any faster-whisper model name (tiny ... large-v3, large-v3-turbo, distil-large-v3) or a local CTranslate2 folder.
WHISPER_MODEL = _str("whisper_model", "large-v3-turbo")
WHISPER_DEVICE = _str("whisper_device", "cuda")
WHISPER_COMPUTE = _str("whisper_compute", "int8_float16")

# ---- translation ----
# "ollama": a model served by Ollama.
# "openai": any server with an OpenAI-compatible /chat/completions API (LM Studio, llama.cpp's llama-server,
#           vLLM, Jan, OpenRouter, OpenAI itself...).
TRANSLATOR = _str("translator", "ollama").lower()
TRANSLATE_URL = _str("translate_url", "") or (
    "http://127.0.0.1:11434" if TRANSLATOR == "ollama" else "https://api.openai.com/v1")
TRANSLATE_MODEL = _str("translate_model", "translategemma:4b")
TRANSLATE_API_KEY = _str("translate_api_key", "")

# ---- voice ----
# "xtts": clones each speaker's voice from the video (GPU, 17 languages, CPML non-commercial model license).
# "piper": one fixed voice per language on the CPU; voices for 50+ languages.
TTS_ENGINE = _str("tts", "xtts").lower()
XTTS_DIR = _path("xtts_dir", MODELS_DIR / "xtts")
ECAPA_DIR = _path("ecapa_dir", MODELS_DIR / "ecapa")
PIPER_DIR = MODELS_DIR / "piper"
TTS_BASE_SPEED = _float("tts_speed", 1.0)
TORCH_DEVICE = _str("torch_device", "cuda")
# Keep the background (music, ambience): Demucs splits off the speech, the clip carries the rest.
SEPARATE = _bool("separate", True)
DEMUCS_MODEL = _str("demucs_model", "htdemucs")
# Speaker diarization: two sentences whose voiceprints are more similar than this are the same person.
SPEAKER_THRESHOLD = _float("speaker_threshold", 0.45)


def _piper_voice() -> Path:
    """The Piper voice: as configured (a file or a voice name in models/piper), else the first one
    downloaded for the target language, preferring medium quality."""
    v = _str("piper_voice", "")
    if v:
        p = Path(v)
        if not p.suffix:
            p = p.with_name(p.name + ".onnx")
        return p if p.is_absolute() else (PIPER_DIR / p if len(p.parts) == 1 else ROOT / p)
    found = sorted(PIPER_DIR.glob(f"{TARGET_LANG}_*.onnx"), key=lambda q: ("-medium" not in q.name, q.name))
    return found[0] if found else PIPER_DIR / f"{TARGET_LANG}_(none).onnx"


PIPER_VOICE = _piper_voice()

# ---- server ----
HOST = _str("host", "127.0.0.1")
PORT = _int("port", 7788)

# ---- cache and idle exit ----
# Downloaded audio and dubbed clips, per video. A video is deleted this many hours after it was last used;
# past the size cap, the least recently used videos go first.
CACHE_DIR = _path("cache_dir", ROOT / "cache")
CACHE_MAX_HOURS = _float("cache_hours", 24)
CACHE_MAX_MB = _float("cache_mb", 2048)
# After this many minutes with no dubbed video playing and no work, the server exits and frees the GPU and RAM.
# The extension starts it again when a dubbed video plays. 0 = never exit.
IDLE_EXIT_MIN = _float("idle_minutes", 15)

# ---- sync (not settings: the pipeline is tuned around these) ----
# When the dub does not fit the original sentence's time, the voice first speaks faster, then the audio
# is time-stretched (pitch kept).
MAX_NATIVE_SPEED = 1.2
MAX_STRETCH = 1.1
# How far (s) the dub may run past the end of its sentence.
SLOT_TAIL = 1.5

# Cached work is redone when any of these change.
PIPELINE_SIGNATURE = "|".join([
    "v1", TARGET_LANG, WHISPER_MODEL, TRANSLATOR, TRANSLATE_MODEL, TTS_ENGINE, PIPER_VOICE.name,
    str(TTS_BASE_SPEED), str(SEPARATE), DEMUCS_MODEL, str(SPEAKER_THRESHOLD),
    str(MAX_NATIVE_SPEED), str(MAX_STRETCH), str(SLOT_TAIL),
])


def summary() -> str:
    return (f"{SOURCE_LANG}->{TARGET_LANG} | whisper {WHISPER_MODEL} | {TRANSLATOR} {TRANSLATE_MODEL} | "
            f"tts {TTS_ENGINE}" + (f" ({PIPER_VOICE.stem})" if TTS_ENGINE == "piper" else ""))
