import json

import httpx

from strdub.translate import OllamaTranslator, OpenAITranslator, clean, lang_name, make_translator


def attach(t, handler):
    t._local.client = httpx.Client(transport=httpx.MockTransport(handler), headers=t._headers())
    return t


def test_ollama_request():
    seen = {}

    def handler(req: httpx.Request):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json={"message": {"content": '"Merhaba dünya."'}})

    t = attach(OllamaTranslator("http://127.0.0.1:11434/", "translategemma:4b", "tr"), handler)
    assert t.translate("Hello world.", "en") == "Merhaba dünya."
    assert seen["model"] == "translategemma:4b"
    prompt = seen["messages"][0]["content"]
    assert "English (en) to Turkish (tr)" in prompt and prompt.endswith("Hello world.")


def test_openai_request_and_key():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"] = str(req.url)
        seen["auth"] = req.headers.get("authorization")
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "<think>hmm</think> Hola."}}]})

    t = attach(OpenAITranslator("http://127.0.0.1:1234/v1", "qwen3", "es", api_key="k"), handler)
    assert t.translate("Hi.", "en", max_words=3) == "Hola."
    assert seen["url"] == "http://127.0.0.1:1234/v1/chat/completions"
    assert seen["auth"] == "Bearer k"
    assert "at most 3 words" in seen["body"]["messages"][0]["content"]


def test_same_language_is_not_translated():
    def handler(req):
        raise AssertionError("no request expected")

    t = attach(OllamaTranslator("http://x", "m", "de"), handler)
    assert t.translate("Hallo.", "de") == "Hallo."


def test_check_problems():
    t = attach(OllamaTranslator("http://x", "missing:1b", "tr"),
               lambda req: httpx.Response(200, json={"models": [{"name": "translategemma:4b"}]}))
    p = t.check()
    assert p.code == "translator_model_missing" and p.arg == "missing:1b"

    t = attach(OpenAITranslator("http://x/v1", "m", "tr", "bad"), lambda req: httpx.Response(401))
    assert t.check().code == "translator_auth"

    def down(req):
        raise httpx.ConnectError("refused")

    assert attach(OllamaTranslator("http://x", "m", "tr"), down).check().code == "translator_unreachable"


def test_factory_and_helpers():
    assert isinstance(make_translator("openai", "u", "m", "tr"), OpenAITranslator)
    assert lang_name("zh-cn") == "Chinese" and lang_name("xx") == "xx"
    assert clean("**`Bonjour`**") == "Bonjour"
