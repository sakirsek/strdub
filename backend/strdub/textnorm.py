"""Text clean-up before speech: numbers, percentages, currencies and ordinals written out in words.

Voice-cloning models do not read digits reliably. XTTS expands numbers itself for its languages, but its
Turkish rules miss suffixes after numbers, decimals, clock times and currencies, so Turkish gets the rules
below. Other languages pass through unchanged (XTTS, and Piper's espeak, read their own numbers).
To add rules for a language, write a function and register it in RULES.
"""

import re
from collections.abc import Callable

# ---- Turkish ----
_ONES = ["", "bir", "iki", "üç", "dört", "beş", "altı", "yedi", "sekiz", "dokuz"]
_TENS = ["", "on", "yirmi", "otuz", "kırk", "elli", "altmış", "yetmiş", "seksen", "doksan"]
_SCALES = ["", "bin", "milyon", "milyar", "trilyon", "katrilyon"]
_VOWELS = "aıoueiöü"
_HARMONY = {"a": "ı", "ı": "ı", "o": "u", "u": "u", "e": "i", "i": "i", "ö": "ü", "ü": "ü"}
_CURRENCY = {"$": "dolar", "€": "avro", "£": "sterlin", "₺": "lira"}


def _three(n: int) -> list[str]:
    h, r = divmod(n, 100)
    t, o = divmod(r, 10)
    out = []
    if h:
        out += ([] if h == 1 else [_ONES[h]]) + ["yüz"]
    if t:
        out.append(_TENS[t])
    if o:
        out.append(_ONES[o])
    return out


def number(n: int) -> str:
    """An integer in Turkish words: 2024 -> 'iki bin yirmi dört'."""
    if n == 0:
        return "sıfır"
    if n < 0:
        return "eksi " + number(-n)
    words: list[str] = []
    scale = 0
    while n:
        n, chunk = divmod(n, 1000)
        if chunk:
            part = _three(chunk)
            if scale == 1 and chunk == 1:
                part = []  # "bin", not "bir bin"
            words = part + ([_SCALES[scale]] if scale else []) + words
        scale += 1
    return " ".join(words)


def ordinal(n: int) -> str:
    """Turkish ordinal: 1 -> 'birinci', 4 -> 'dördüncü'."""
    w = number(n)
    if w.endswith("dört"):
        return w[:-4] + "dördüncü"
    last_vowel = next(c for c in reversed(w) if c in _VOWELS)
    v = _HARMONY[last_vowel]
    return w + ("nc" + v if w[-1] in _VOWELS else v + "nc" + v)


def _decimal(m: re.Match) -> str:
    whole, frac = m.group(1), m.group(2)
    lead = len(frac) - len(frac.lstrip("0"))
    frac_words = " ".join(["sıfır"] * lead + ([number(int(frac))] if frac.strip("0") else []))
    return f"{number(int(whole))} virgül {frac_words}"


def turkish(text: str) -> str:
    s = text
    # a suffix joined to a number with an apostrophe (2024'te, 14:30'da): drop the apostrophe
    s = re.sub(r"(\d)['’](?=[a-zçğıöşü])", r"\1", s)
    # thousands separators: 2.000.000 -> 2000000
    s = re.sub(r"\b\d{1,3}(?:\.\d{3})+\b(?!,\d)", lambda m: m.group(0).replace(".", ""), s)
    # percent: %20 / % 20 / %3,5
    s = re.sub(r"%\s?(\d+(?:,\d+)?)", r"yüzde \1", s)
    # currency: $5 / 5$ / 5 $
    s = re.sub(r"([$€£₺])\s?(\d+(?:,\d+)?)", lambda m: f"{m.group(2)} {_CURRENCY[m.group(1)]}", s)
    s = re.sub(r"(\d+(?:,\d+)?)\s?([$€£₺])", lambda m: f"{m.group(1)} {_CURRENCY[m.group(2)]}", s)
    # ordinal: "3. sınıf" (a period followed by a lowercase word)
    s = re.sub(r"\b(\d+)\.(?=\s+[a-zçğıöşü])", lambda m: ordinal(int(m.group(1))), s)
    # clock time: 14:30
    s = re.sub(r"\b(\d{1,2}):(\d{2})(?!\d)", lambda m: f"{number(int(m.group(1)))} {number(int(m.group(2)))}", s)
    # decimal: 3,5
    s = re.sub(r"\b(\d+),(\d+)\b", _decimal, s)
    # integers
    s = re.sub(r"\d+", lambda m: number(int(m.group(0))), s)
    s = s.replace("&", " ve ").replace("+", " artı ")
    return re.sub(r"\s+", " ", s).strip()


# language code -> rules
RULES: dict[str, Callable[[str], str]] = {"tr": turkish}


def normalize(text: str, lang: str) -> str:
    rules = RULES.get(lang.split("-")[0].lower())
    return rules(text) if rules else re.sub(r"\s+", " ", text).strip()


def fold_case(text: str, lang: str) -> str:
    """Lowercase for comparing words; Turkish and Azerbaijani have dotted and dotless i."""
    if lang.split("-")[0].lower() in ("tr", "az"):
        text = text.replace("I", "ı").replace("İ", "i")
    return text.lower()
