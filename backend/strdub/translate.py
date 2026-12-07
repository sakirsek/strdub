"""Translation with a large language model.

Two backends share one prompt:

* ``OllamaTranslator``: a model served by Ollama (default: TranslateGemma 4B).
* ``OpenAITranslator``: any server with an OpenAI-compatible ``/chat/completions`` API: LM Studio,
  llama.cpp's llama-server, vLLM, Jan, OpenRouter, OpenAI...

Pick one with ``translator`` in config.toml; ``make_translator`` builds it.
"""

import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

from .problem import Problem

log = logging.getLogger("strdub")

LANG_NAMES = {
    "af": "Afrikaans", "am": "Amharic", "ar": "Arabic", "az": "Azerbaijani", "be": "Belarusian",
    "bg": "Bulgarian", "bn": "Bengali", "bs": "Bosnian", "ca": "Catalan", "cs": "Czech", "cy": "Welsh",
    "da": "Danish", "de": "German", "el": "Greek", "en": "English", "es": "Spanish", "et": "Estonian",
    "eu": "Basque", "fa": "Persian", "fi": "Finnish", "fil": "Filipino", "fr": "French", "ga": "Irish",
    "gl": "Galician", "gu": "Gujarati", "he": "Hebrew", "hi": "Hindi", "hr": "Croatian", "hu": "Hungarian",
    "hy": "Armenian", "id": "Indonesian", "is": "Icelandic", "it": "Italian", "ja": "Japanese",
    "ka": "Georgian", "kk": "Kazakh", "km": "Khmer", "kn": "Kannada", "ko": "Korean", "lt": "Lithuanian",
    "lv": "Latvian", "mk": "Macedonian", "ml": "Malayalam", "mn": "Mongolian", "mr": "Marathi", "ms": "Malay",
    "my": "Burmese", "ne": "Nepali", "nl": "Dutch", "no": "Norwegian", "pa": "Punjabi", "pl": "Polish",
    "pt": "Portuguese", "ro": "Romanian", "ru": "Russian", "sk": "Slovak", "sl": "Slovenian", "sq": "Albanian",
    "sr": "Serbian", "sv": "Swedish", "sw": "Swahili", "ta": "Tamil", "te": "Telugu", "th": "Thai",
    "tl": "Tagalog", "tr": "Turkish", "uk": "Ukrainian", "ur": "Urdu", "uz": "Uzbek", "vi": "Vietnamese",
    "zh": "Chinese", "zu": "Zulu",
}

# The prompt format from the TranslateGemma model card. Other instruction-tuned models follow it too.
PROMPT = (
    "You are a professional {src} ({s}) to {tgt} ({t}) translator. Your goal is to accurately convey "
    "the meaning and nuances of the original {src} text while adhering to {tgt} grammar, vocabulary, "
    "and cultural sensitivities.\n"
    "Produce only the {tgt} translation, without any additional explanations or commentary. "
    "Please translate the following {src} text into {tgt}:\n\n\n{text}"
)

# A short translation for dubbing: used when the full one would not fit the original sentence's time.
SHORT_PROMPT = (
    "You are a professional {src} ({s}) to {tgt} ({t}) translator. Produce a SHORT, natural spoken {tgt} "
    "translation for dubbing: at most {n} words. Keep the core meaning, drop filler words and repetitions. "
    "Output only the {tgt} translation.\n\n{text}"
)


def lang_name(code: str) -> str:
    return LANG_NAMES.get(code) or LANG_NAMES.get(code.split("-")[0]) or code


class Translator:
    name = "base"

    def __init__(self, url: str, model: str, target: str):
        self.url = url.rstrip("/")
        self.model = model
        self.target = target
        self._local = threading.local()  # one connection per thread (prefetching runs on its own thread)

    @property
    def client(self) -> httpx.Client:
        c = getattr(self._local, "client", None)
        if c is None:
            c = self._local.client = httpx.Client(timeout=120, headers=self._headers())
        return c

    def _headers(self) -> dict:
        return {}

    def check(self) -> Problem | None:
        """What stops translation right now, or None."""
        return None

    def ensure_running(self) -> None:
        """Start the translation server if this backend knows how."""

    def warmup(self) -> None:
        self.translate("Hello.", "en")

    def release(self) -> None:
        """Free the model's memory when StrDub exits, if the backend allows it."""

    def translate(self, text: str, src: str, max_words: int | None = None, target: str | None = None) -> str:
        """Translates into target (default: the translator's own target language).
        With max_words, asks for a short dubbing translation of at most that many words."""
        tgt = target or self.target
        if src == tgt and not max_words:
            return text
        prompt = (SHORT_PROMPT if max_words else PROMPT).format(
            src=lang_name(src), s=src, tgt=lang_name(tgt), t=tgt, text=text, n=max_words,
        )
        return clean(self._complete(prompt))

    def _complete(self, prompt: str) -> str:
        raise NotImplementedError


class OllamaTranslator(Translator):
    name = "ollama"

    def __init__(self, url: str, model: str, target: str):
        super().__init__(url, model, target)
        self._proc: subprocess.Popen | None = None  # set if StrDub started Ollama

    def check(self) -> Problem | None:
        try:
            tags = self.client.get(f"{self.url}/api/tags", timeout=5).json()
        except Exception:
            return Problem("translator_unreachable", f"Cannot reach Ollama at {self.url}. Start the Ollama app.",
                           self.url)
        names = {m.get("name") for m in tags.get("models", [])}
        if self.model not in names and f"{self.model}:latest" not in names:
            return Problem("translator_model_missing",
                           f"Ollama has no model '{self.model}'. Install it with: ollama pull {self.model}",
                           self.model)
        return None

    def ensure_running(self) -> None:
        """Start Ollama hidden if it is installed on this computer but not running (one-click start)."""
        try:
            self.client.get(f"{self.url}/api/tags", timeout=2)
            return
        except Exception:
            pass
        u = urlparse(self.url)
        if u.hostname not in ("127.0.0.1", "localhost") or (u.port or 11434) != 11434:
            return
        exe = shutil.which("ollama")
        if not exe and sys.platform == "win32":
            cand = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
            exe = str(cand) if cand.exists() else None
        if not exe:
            return
        log.info("Ollama is not running; starting it (%s serve)...", exe)
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        self._proc = subprocess.Popen([exe, "serve"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL, creationflags=flags)
        for _ in range(60):
            time.sleep(0.5)
            try:
                self.client.get(f"{self.url}/api/tags", timeout=2)
                return
            except Exception:
                pass
        log.warning("Ollama did not come up within 30 s.")

    def release(self) -> None:
        """Unload the model from Ollama (and the GPU) right away; stop Ollama too if StrDub started it."""
        try:
            self.client.post(f"{self.url}/api/generate", json={"model": self.model, "keep_alive": 0}, timeout=5)
        except Exception:
            pass
        if self._proc is not None and self._proc.poll() is None:
            time.sleep(0.5)  # give the model process time to exit
            self._proc.terminate()

    def _complete(self, prompt: str) -> str:
        r = self.client.post(f"{self.url}/api/chat", json={
            "model": self.model,
            "stream": False,
            "keep_alive": "30m",
            "messages": [{"role": "user", "content": prompt}],
            "options": {"temperature": 0, "num_ctx": 1024, "num_predict": 256},
        })
        r.raise_for_status()
        return r.json()["message"]["content"]


class OpenAITranslator(Translator):
    name = "openai"

    def __init__(self, url: str, model: str, target: str, api_key: str = ""):
        self.api_key = api_key
        super().__init__(url, model, target)

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    def check(self) -> Problem | None:
        try:
            r = self.client.get(f"{self.url}/models", timeout=5)
        except Exception:
            return Problem("translator_unreachable",
                           f"Cannot reach the translation server at {self.url}. Is it running?", self.url)
        if r.status_code in (401, 403):
            return Problem("translator_auth", f"The translation server at {self.url} refused the API key.",
                           self.url)
        return None

    def _complete(self, prompt: str) -> str:
        r = self.client.post(f"{self.url}/chat/completions", json={
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
            "max_tokens": 256,
            "stream": False,
        })
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"] or ""


def make_translator(kind: str, url: str, model: str, target: str, api_key: str = "") -> Translator:
    if kind == "ollama":
        return OllamaTranslator(url, model, target)
    if kind == "openai":
        return OpenAITranslator(url, model, target, api_key)
    raise ValueError(f"Unknown translator '{kind}': use 'ollama' or 'openai'")


def clean(s: str) -> str:
    s = re.sub(r"<think>.*?</think>", " ", s, flags=re.S)  # reasoning models: keep only the answer
    s = s.replace("`", "").replace("*", "").replace("_", " ")
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'“”":
        s = s[1:-1].strip()
    return s
