import importlib

import pytest

from strdub import config


@pytest.fixture
def reload_config(monkeypatch, tmp_path):
    def load(toml: str | None = None, **env):
        path = tmp_path / "config.toml"
        if toml is not None:
            path.write_text(toml, encoding="utf-8")
        monkeypatch.setenv("STRDUB_CONFIG", str(path))
        for k, v in env.items():
            monkeypatch.setenv("STRDUB_" + k.upper(), v)
        return importlib.reload(config)

    yield load
    monkeypatch.undo()
    importlib.reload(config)


def test_defaults(reload_config):
    c = reload_config()
    assert c.FILE_ERROR is None
    assert (c.TARGET_LANG, c.SOURCE_LANG, c.TRANSLATOR, c.TTS_ENGINE) == ("tr", "auto", "ollama", "xtts")
    assert c.TRANSLATE_URL == "http://127.0.0.1:11434"
    assert c.PORT == 7788 and c.SEPARATE is True


def test_file_then_env(reload_config):
    c = reload_config('target_lang = "de"\ntranslator = "openai"\nseparate = false\nport = 9000\n',
                      port="9100")
    assert c.TARGET_LANG == "de"
    assert c.TRANSLATOR == "openai" and c.TRANSLATE_URL == "https://api.openai.com/v1"
    assert c.SEPARATE is False
    assert c.PORT == 9100  # the environment wins over the file


def test_cache_signature(reload_config):
    """The dub language is kept per video (changing it redoes only the translations), so it is not part of
    the signature; the models are."""
    a = reload_config('target_lang = "de"').PIPELINE_SIGNATURE
    assert a == reload_config('target_lang = "es"').PIPELINE_SIGNATURE
    assert a != reload_config('target_lang = "de"\ntranslate_model = "qwen3:8b"').PIPELINE_SIGNATURE


def test_piper_voice_per_language(reload_config, tmp_path, monkeypatch):
    c = reload_config()
    monkeypatch.setattr(c, "PIPER_DIR", tmp_path)
    for name in ("de_DE-thorsten-high", "de_DE-thorsten-medium", "sw_CD-lanfrica-medium"):
        (tmp_path / f"{name}.onnx").write_bytes(b"")
    assert c.piper_voice_for("de").name == "de_DE-thorsten-medium.onnx"  # medium preferred
    assert c.piper_voice_for("pt-BR").name.startswith("pt_")  # none: a path that does not exist
    assert not c.piper_voice_for("pt").exists()
    assert c.piper_langs() == ["de", "sw"]


def test_sections_are_rejected(reload_config):
    c = reload_config('[translate]\nmodel = "x"\n')
    assert c.FILE_ERROR and "section" in c.FILE_ERROR


def test_broken_file_is_reported(reload_config):
    c = reload_config('target_lang = "de\n')
    assert c.FILE_ERROR


def test_piper_voice_by_name(reload_config):
    c = reload_config('piper_voice = "de_DE-thorsten-medium"')
    assert c.PIPER_VOICE == c.PIPER_DIR / "de_DE-thorsten-medium.onnx"


def test_example_file_matches_defaults(reload_config):
    """config.example.toml documents every setting with its default value."""
    c = reload_config(config.EXAMPLE_FILE.read_text(encoding="utf-8"))
    assert c.FILE_ERROR is None
    d = reload_config()
    for name in ("TARGET_LANG", "SOURCE_LANG", "WHISPER_MODEL", "TRANSLATOR", "TRANSLATE_URL", "TRANSLATE_MODEL",
                 "TTS_ENGINE", "SEPARATE", "DEMUCS_MODEL", "SPEAKER_THRESHOLD", "HOST", "PORT", "CACHE_DIR",
                 "CACHE_MAX_HOURS", "CACHE_MAX_MB", "IDLE_EXIT_MIN", "PIPELINE_SIGNATURE"):
        assert getattr(c, name) == getattr(d, name), name
