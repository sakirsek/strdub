"""Downloads the models the settings in config.toml need.

    uv run python -m strdub.download                  # what config.toml needs
    uv run python -m strdub.download --list-voices    # Piper voices for target_lang
    uv run python -m strdub.download --piper-voice de_DE-thorsten-high
    uv run python -m strdub.download --with-piper     # also a Piper voice as XTTS's fallback
    uv run python -m strdub.download --lang sw        # also a Piper voice for another language

What is already there is skipped, and an interrupted download resumes where it stopped.

* XTTS v2 (coqui/XTTS-v2), only after you accept the Coqui Public Model License (non-commercial use)
* ECAPA speaker model (speechbrain/spkrec-ecapa-voxceleb, Apache-2.0), for XTTS's per-speaker voices
* a Piper voice for target_lang (rhasspy/piper-voices), for tts = "piper" or a language XTTS does not
  speak; with --lang, one for that language too (the extension then offers it)
* the translation model (`ollama pull`), for translator = "ollama"

Whisper and Demucs download themselves the first time the server starts.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

from . import config
from .tts import XTTS_LANGS, xtts_lang

HF = "https://huggingface.co"
XTTS_REPO = "coqui/XTTS-v2"
XTTS_FILES = ("config.json", "model.pth", "vocab.json", "speakers_xtts.pth")
XTTS_LICENSE = f"{HF}/{XTTS_REPO}/blob/main/LICENSE.txt"
ECAPA_REPO = "speechbrain/spkrec-ecapa-voxceleb"
ECAPA_FILES = ("hyperparams.yaml", "embedding_model.ckpt", "mean_var_norm_emb.ckpt", "classifier.ckpt",
               "label_encoder.txt")
PIPER_REPO = "rhasspy/piper-voices"

CONNS = 8                 # parallel connections for a large file (single Hugging Face connections can be slow)
CHUNK = 16 * 1024 * 1024
CHUNK_DEADLINE = 25       # s: a chunk not finished in this time is retried on a new connection


def hf_url(repo: str, path: str) -> str:
    return f"{HF}/{repo}/resolve/main/{path}"


def fetch(url: str, dest: Path) -> None:
    """Downloads url to dest. Large files come in parallel ranged chunks; a rerun skips finished chunks."""
    if dest.exists():
        print(f"  have {dest.name}")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    with httpx.Client(follow_redirects=True, timeout=60) as c:
        r = c.head(url)
        r.raise_for_status()
        size = int(r.headers.get("x-linked-size") or r.headers.get("content-length") or 0)
        final = str(r.url)
    if size < 8 * 1024 * 1024:  # small file: in one go
        with httpx.Client(follow_redirects=True, timeout=300) as c:
            data = c.get(url).raise_for_status().content
        tmp = dest.with_name(dest.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(dest)
        print(f"  got  {dest.name} ({len(data) / 1e6:.1f} MB)")
        return
    part = dest.with_name(dest.name + ".part")
    done_file = dest.with_name(dest.name + ".done")
    if not part.exists() or part.stat().st_size != size:
        with open(part, "wb") as f:
            f.truncate(size)
        done_file.unlink(missing_ok=True)
    finished = {int(x) for x in done_file.read_text().split()} if done_file.exists() else set()
    ranges = [(i, a, min(a + CHUNK, size) - 1) for i, a in enumerate(range(0, size, CHUNK)) if i not in finished]
    lock = threading.Lock()
    got = [sum(min(CHUNK, size - i * CHUNK) for i in finished)]
    t0, base = time.time(), got[0]

    def worker() -> None:
        with httpx.Client(follow_redirects=True, timeout=15) as c, open(part, "r+b") as f:
            while True:
                with lock:
                    if not ranges:
                        return
                    i, a, b = ranges.pop(0)
                for attempt in range(12):
                    pos = a
                    try:
                        u = final if attempt % 4 != 3 else url  # re-resolve if the signed URL expired
                        with c.stream("GET", u, headers={"Range": f"bytes={a}-{b}"}) as r:
                            if r.status_code != 206:
                                raise RuntimeError(f"HTTP {r.status_code}")
                            started = time.time()
                            for data in r.iter_bytes(1 << 20):
                                if time.time() - started > CHUNK_DEADLINE:
                                    raise TimeoutError("slow connection")
                                f.seek(pos)
                                f.write(data)
                                pos += len(data)
                                with lock:
                                    got[0] += len(data)
                        if pos != b + 1:
                            raise RuntimeError("short chunk")
                        with lock:
                            finished.add(i)
                            done_file.write_text(" ".join(map(str, sorted(finished))))
                        break
                    except Exception as e:
                        with lock:
                            got[0] -= pos - a
                        time.sleep(1)
                        if attempt == 11:
                            print(f"  chunk {i} failed: {e}")

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(CONNS)]
    for t in threads:
        t.start()
    while any(t.is_alive() for t in threads):
        time.sleep(5)
        el = time.time() - t0
        print(f"  {dest.name}: {got[0] / 1e6:.0f}/{size / 1e6:.0f} MB  {(got[0] - base) / el / 1e6:.1f} MB/s",
              flush=True)
    n_chunks = (size + CHUNK - 1) // CHUNK
    if len(finished) != n_chunks:
        raise RuntimeError(f"{dest.name}: {len(finished)}/{n_chunks} chunks downloaded; run again to resume")
    part.replace(dest)
    done_file.unlink(missing_ok=True)
    print(f"  got  {dest.name} ({size / 1e6:.0f} MB, {time.time() - t0:.0f} s)")


# ---- the models ----
def xtts(accept: bool) -> bool:
    if all((config.XTTS_DIR / f).exists() for f in XTTS_FILES):
        print(f"XTTS v2: already in {config.XTTS_DIR}")
        return True
    print("XTTS v2 is licensed under the Coqui Public Model License: non-commercial use only.\n"
          f"  {XTTS_LICENSE}")
    if not accept:
        try:
            accept = input('Type "y" to accept it and download XTTS v2 (~1.9 GB): ').strip().lower() in ("y", "yes")
        except EOFError:
            accept = False
    if not accept:
        print("  Skipped. Without XTTS, set tts = \"piper\" in config.toml.")
        return False
    for f in XTTS_FILES:
        fetch(hf_url(XTTS_REPO, f), config.XTTS_DIR / f)
    return True


def ecapa() -> None:
    print("ECAPA speaker model:")
    for f in ECAPA_FILES:
        fetch(hf_url(ECAPA_REPO, f), config.ECAPA_DIR / f)


def piper_catalog() -> dict:
    with httpx.Client(follow_redirects=True, timeout=120) as c:
        return c.get(hf_url(PIPER_REPO, "voices.json")).raise_for_status().json()


def piper_voices(catalog: dict, lang: str) -> list[dict]:
    fam = lang.split("-")[0]
    order = {"medium": 0, "high": 1, "low": 2, "x_low": 3}
    vs = [v for v in catalog.values() if v["language"]["family"] == fam]
    return sorted(vs, key=lambda v: (order.get(v["quality"], 9), v["key"]))


def piper(name: str | None, lang: str) -> None:
    have = config.piper_voice_for(lang)
    if not name and have.exists():
        print(f"Piper voice for '{lang}': already have {have.name}")
        return
    catalog = piper_catalog()
    if name:
        v = catalog.get(name)
        if v is None:
            raise SystemExit(f"No Piper voice named '{name}'. See --list-voices.")
    else:
        vs = piper_voices(catalog, lang)
        if not vs:
            raise SystemExit(f"Piper has no voice for '{lang}'.")
        v = vs[0]
    print(f"Piper voice {v['key']} ({v['language']['name_english']}, {v['quality']}):")
    for path in v["files"]:
        if path.endswith((".onnx", ".onnx.json")):
            fetch(hf_url(PIPER_REPO, path), config.PIPER_DIR / Path(path).name)
    print("  Each Piper voice has its own license: see its MODEL_CARD at "
          f"{HF}/{PIPER_REPO}/tree/main/{Path(next(iter(v['files']))).parent.as_posix()}")


def ollama() -> None:
    model = config.TRANSLATE_MODEL
    try:
        tags = httpx.get(f"{config.TRANSLATE_URL}/api/tags", timeout=5).json()
        if any(m.get("name") in (model, f"{model}:latest") for m in tags.get("models", [])):
            print(f"Ollama: already has {model}")
            return
    except Exception:
        pass
    exe = shutil.which("ollama")
    if not exe and sys.platform == "win32":
        cand = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
        exe = str(cand) if cand.exists() else None
    if not exe:
        print(f"! Ollama is not installed. Install it from https://ollama.com, then run: ollama pull {model}")
        return
    print(f"Ollama: pulling {model}...")
    subprocess.run([exe, "pull", model], check=True)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="python -m strdub.download", description=__doc__.split("\n\n")[0])
    ap.add_argument("--piper-voice", help="download this Piper voice (see --list-voices)")
    ap.add_argument("--with-piper", action="store_true", help="also download a Piper voice as XTTS's fallback")
    ap.add_argument("--list-voices", action="store_true", help="list the Piper voices for target_lang (or --lang)")
    ap.add_argument("--lang", help="also download a Piper voice for this language, so the extension can offer it "
                                   "(for a language the main voice engine does not speak)")
    args = ap.parse_args()
    if config.FILE_ERROR:
        raise SystemExit(f"config.toml is invalid: {config.FILE_ERROR}")
    lang = (args.lang or config.TARGET_LANG).lower()

    if args.list_voices:
        for v in piper_voices(piper_catalog(), lang):
            print(f"{v['key']:40} {v['quality']:8} {v['num_speakers']} speaker(s)")
        return

    print(f"Settings: {config.summary()}\n")
    if config.TTS_ENGINE == "xtts":
        if xtts(os.environ.get("COQUI_TOS_AGREED") == "1"):
            ecapa()
        if xtts_lang(config.TARGET_LANG) is None:
            print(f"XTTS v2 does not speak '{config.TARGET_LANG}' (it speaks {', '.join(XTTS_LANGS)}): "
                  "a Piper voice reads it.")
        if args.with_piper or args.piper_voice or xtts_lang(config.TARGET_LANG) is None:
            piper(args.piper_voice, config.TARGET_LANG)
    else:
        piper(args.piper_voice, config.TARGET_LANG)
    if args.lang and lang != config.TARGET_LANG:
        piper(None, lang)
    if config.TRANSLATOR == "ollama":
        ollama()
    else:
        print(f"Translation: {config.TRANSLATOR} server at {config.TRANSLATE_URL}, model {config.TRANSLATE_MODEL} "
              "(nothing to download here)")
    print("\nWhisper and Demucs download themselves the first time the server starts.")


if __name__ == "__main__":
    main()
