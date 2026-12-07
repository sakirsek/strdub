"""Speech recognition: voice activity detection finds speech windows, Whisper writes them out with word
timestamps, and the words are split into sentences, the units that get dubbed."""

import re
from dataclasses import dataclass

import numpy as np
from faster_whisper import WhisperModel
from faster_whisper.vad import VadOptions, get_speech_timestamps

SR = 16000
MAX_WINDOW = 28.0  # Whisper works on 30 s windows
MAX_UNIT = 8.0     # target upper length of one dubbing unit (s)

# A sample text that steers Whisper toward writing punctuation (English videos)
STYLE_PROMPT = "Hello, and welcome back. Today, we're going to talk about something interesting."

_END = (".", "?", "!", "…", "。", "？", "！")
# Abbreviations that do not end a sentence
_ABBR = {"mr.", "mrs.", "ms.", "dr.", "prof.", "st.", "vs.", "etc.", "e.g.", "i.e.", "u.s.", "jr.", "sr."}
# Good places to split a long sentence: before these words
_CONJ = {"and", "but", "so", "because", "which", "then", "or", "when", "if", "although", "while", "where", "who"}
_NOISE = re.compile(r"\[[^\]]*\]|\([^)]*\)|[♪♫]+")

Word = tuple[float, float, str]


@dataclass
class Window:
    start: float
    end: float
    done: bool = False
    id: int = -1


@dataclass
class Sentence:
    start: float
    end: float
    text: str


def speech_windows(audio: np.ndarray) -> list[Window]:
    """Splits audio into speech windows of at most ~28 s with silence between them.
    Times are relative to the start of the given audio."""
    opts = VadOptions(min_silence_duration_ms=400, speech_pad_ms=150, max_speech_duration_s=MAX_WINDOW - 2)
    chunks = get_speech_timestamps(audio, opts)
    windows: list[Window] = []
    for c in chunks:
        s, e = c["start"] / SR, c["end"] / SR
        if windows and e - windows[-1].start <= MAX_WINDOW:
            windows[-1].end = e
        else:
            windows.append(Window(s, e))
    return windows


class Transcriber:
    def __init__(self, model_name: str, device: str, compute_type: str):
        self.model = WhisperModel(model_name, device=device, compute_type=compute_type)

    def transcribe(self, audio: np.ndarray, offset: float, lang: str | None,
                   prompt: str | None = None) -> tuple[list[Sentence], str]:
        """audio: the window's audio; offset: where the window starts in the video.
        With lang None the language is detected. Returns (sentences, language)."""
        if not prompt or not re.search(r"[.?!。？！]", prompt):
            prompt = STYLE_PROMPT if lang in (None, "en") else None
        segments, info = self.model.transcribe(
            audio,
            language=lang,
            beam_size=5,
            word_timestamps=True,
            condition_on_previous_text=False,
            vad_filter=False,
            initial_prompt=prompt,
        )
        words: list[Word] = []
        for seg in segments:
            for w in seg.words or []:
                words.append((w.start + offset, w.end + offset, w.word))
        detected = info.language if info.language_probability >= 0.5 else "en"
        return split_sentences(words), (lang or detected)


def _is_sentence_end(word: str) -> bool:
    w = word.strip().lower()
    if not w.endswith(_END):
        return False
    return w not in _ABBR


def split_sentences(words: list[Word]) -> list[Sentence]:
    # 1) rough split at punctuation and long pauses
    groups: list[list[Word]] = []
    cur: list[Word] = []
    for i, (s, e, w) in enumerate(words):
        cur.append((s, e, w))
        nxt = words[i + 1] if i + 1 < len(words) else None
        gap = (nxt[0] - e) if nxt else 99.0
        if _is_sentence_end(w) or gap > 0.9:
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    # 2) split what is still too long at its most natural point (for unpunctuated speech)
    parts: list[list[Word]] = []
    for g in groups:
        parts.extend(_split_long(g))
    out = [s for s in (_make(p) for p in parts) if s.text]
    return _merge_short(out)


def _split_long(words: list[Word]) -> list[list[Word]]:
    if len(words) < 4 or words[-1][1] - words[0][0] <= MAX_UNIT:
        return [words]
    best, best_i = None, None
    for i in range(1, len(words)):
        left = words[i - 1][1] - words[0][0]
        right = words[-1][1] - words[i][0]
        if left < 2.0 or right < 1.5:
            continue
        score = words[i][0] - words[i - 1][1]  # length of the pause
        if words[i - 1][2].strip().endswith((",", ";", ":", "—", "-", "，", "、")):
            score += 0.5
        if words[i][2].strip().lower().strip(",.") in _CONJ:
            score += 0.25
        score -= abs(left - right) / 40  # slightly prefer a balanced split
        if best is None or score > best:
            best, best_i = score, i
    if best_i is None:
        return [words]
    return _split_long(words[:best_i]) + _split_long(words[best_i:])


def _make(words: list[Word]) -> Sentence:
    text = "".join(w for _, _, w in words).strip()
    text = _NOISE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not re.search(r"\w", text):
        text = ""
    return Sentence(words[0][0], words[-1][1], text)


def _merge_short(items: list[Sentence]) -> list[Sentence]:
    """Joins very short pieces such as 'Okay.' with the next one: the translation reads more naturally."""
    out: list[Sentence] = []
    i = 0
    while i < len(items):
        s = items[i]
        while (
            i + 1 < len(items)
            and (len(s.text.split()) < 3 or s.end - s.start < 1.0)
            and items[i + 1].start - s.end < 0.5
            and items[i + 1].end - s.start < MAX_UNIT
        ):
            n = items[i + 1]
            s = Sentence(s.start, n.end, f"{s.text} {n.text}")
            i += 1
        out.append(s)
        i += 1
    return out
