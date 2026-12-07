from types import SimpleNamespace

from strdub import tts as T


def cfg(engine: str, piper: list[str]):
    return SimpleNamespace(TTS_ENGINE=engine, piper_langs=lambda: piper)


def test_xtts_languages_plus_piper_voices():
    langs = T.languages(cfg("xtts", ["sw", "tr"]))
    assert "tr" in langs and "zh" in langs and "zh-cn" not in langs
    assert "sw" in langs  # a Piper voice on disk adds its language
    assert langs == sorted(set(langs))


def test_piper_offers_only_downloaded_voices():
    assert T.languages(cfg("piper", ["de"])) == ["de"]
    assert T.languages(cfg("piper", [])) == []


def test_xtts_language_codes():
    assert T.xtts_lang("zh") == "zh-cn" and T.xtts_lang("zh-TW") == "zh-cn"
    assert T.xtts_lang("tr") == "tr" and T.xtts_lang("sw") is None
    assert T.base_lang("pt-BR") == "pt"
