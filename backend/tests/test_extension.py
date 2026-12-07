"""The extension's texts: every message the scripts use exists in every language, with the same placeholders."""

import json
import re
from pathlib import Path

EXT = Path(__file__).resolve().parents[2] / "extension"


def locales() -> dict[str, dict]:
    return {p.parent.name: json.loads(p.read_text(encoding="utf-8")) for p in EXT.glob("_locales/*/messages.json")}


def used_keys() -> set[str]:
    keys = set()
    for p in EXT.glob("*.js"):
        s = p.read_text(encoding="utf-8")
        # literal keys only: 'problem_' + code and the like are checked in test_problem_codes_have_messages
        keys |= set(re.findall(r"\bT\('(\w+)'(?!\s*\+)", s))
        keys |= set(re.findall(r"getMessage\('(\w+)'(?!\s*\+)", s))
        for k in re.findall(r"\btl\('(\w+)'\)", s):
            keys |= {k, k + "Plain"}
    keys |= set(re.findall(r'data-i18n(?:-title|-aria-label)?="(\w+)"', (EXT / "popup.html").read_text(encoding="utf-8")))
    manifest = (EXT / "manifest.json").read_text(encoding="utf-8")
    keys |= set(re.findall(r"__MSG_(\w+)__", manifest))
    return keys


def test_default_locale_exists():
    manifest = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["default_locale"] in locales()


def test_used_keys_exist():
    keys = used_keys()
    assert len(keys) > 50
    for lang, msgs in locales().items():
        missing = sorted(keys - msgs.keys())
        assert not missing, f"{lang}: {missing}"


def test_locales_match():
    ls = locales()
    en = ls["en"]
    for lang, msgs in ls.items():
        assert msgs.keys() == en.keys(), lang
        for k, v in msgs.items():
            ph = lambda m: sorted(set(re.findall(r"\{\d\}", m["message"])))  # noqa: E731
            assert ph(v) == ph(en[k]), f"{lang}.{k}: placeholders differ from English"
            assert "$" not in v["message"], f"{lang}.{k}: '$' has a special meaning in Chrome messages"


def test_problem_codes_have_messages():
    server_codes = set()
    for p in (EXT.parent / "backend" / "strdub").glob("*.py"):
        server_codes |= set(re.findall(r'Problem\("(\w+)"', p.read_text(encoding="utf-8")))
    assert server_codes
    for code in server_codes:
        assert f"problem_{code}" in locales()["en"], code
