"""HTTP API. The extension talks only to this server (127.0.0.1)."""

import logging
import os
import re
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from . import config
from . import tts as T
from .problem import Problem

engine = None
load_error: Problem | None = None
on_shutdown = None  # the tray app hooks its own shutdown here; without it the process ends
_VID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_LANG = r"^[a-z]{2,3}(-[a-z]{2,4})?$"
log = logging.getLogger("strdub")


def _load() -> None:
    global engine, load_error
    if config.FILE_ERROR:
        log.error("Settings file is invalid: %s", config.FILE_ERROR)
        load_error = Problem("config_invalid", f"The settings file is invalid: {config.FILE_ERROR}",
                             config.FILE_ERROR)
        return
    try:
        from .engine import Engine  # the heavy models load here

        engine = Engine()
        engine.on_idle = stop_app
    except Exception as e:
        log.exception("The models could not load")
        load_error = Problem("load_failed", f"The models could not load: {e}", str(e))


def stop_app() -> None:
    """Unloads the translation model from the GPU and exits (Stop, or a long idle time)."""
    try:
        if engine is not None:
            engine.translator.release()
    finally:
        (on_shutdown or (lambda: os._exit(0)))()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Models load in the background: the server answers at once and the extension can show "loading".
    threading.Thread(target=_load, name="strdub-load", daemon=True).start()
    # Clean the cache right away (while the models load); after that the engine does it hourly.
    from . import cache

    threading.Thread(target=cache.prune_default, name="strdub-prune", daemon=True).start()
    yield


app = FastAPI(title="StrDub", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origin_regex=r"chrome-extension://.*", allow_methods=["*"], allow_headers=["*"])


def _check(video_id: str) -> None:
    if not _VID.match(video_id):
        raise HTTPException(400, "Invalid video id")


def _engine():
    if engine is None:
        # 503 = loading (the extension waits), 500 = could not load (the extension does not hold the video)
        if load_error:
            raise HTTPException(500, load_error.json())
        raise HTTPException(503, "The models are loading")
    return engine


def problem() -> Problem | None:
    if engine is not None:
        return engine.translator.check()
    return load_error or Problem("loading", "The models are loading…")


@app.get("/health")
def health():
    p = problem()
    return {
        "ok": p is None,
        "loading": engine is None and load_error is None,
        **(p.json() if p else {"problem": None, "problem_code": None, "problem_arg": None}),
        "source": config.SOURCE_LANG,
        "target": config.TARGET_LANG,  # the default; the extension can ask for any of "targets"
        "targets": engine.languages() if engine else T.languages(config),
        "whisper": config.WHISPER_MODEL,
        "translator": config.TRANSLATE_MODEL,
        "tts": (engine.tts.name if engine.tts.clones else f"{engine.tts.name}:{engine.tts.voice_name}") if engine else None,
        "clone": bool(engine and engine.tts.clones),
        "background": bool(engine and engine.separator is not None),
        "idle_exit_min": config.IDLE_EXIT_MIN,
    }


@app.get("/jobs/{video_id}")
def poll(video_id: str, t: float | None = None, since: int = 0, retry: bool = Query(False),
         mode: str = Query("dub", pattern="^(dub|subs)$"), play: bool = Query(True),
         target: str | None = Query(None, pattern=_LANG)):
    _check(video_id)
    eng = _engine()
    if target and target not in eng.languages():
        raise HTTPException(400, Problem("target_unsupported",
                                         f"The voice models cannot dub into '{target}'", target).json())
    return eng.poll(video_id, t, since, retry, mode, play, target)


@app.post("/shutdown")
def shutdown(x_strdub: str | None = Header(None), origin: str | None = Header(None)):
    """The extension's "Stop server": unloads the translation model from the GPU and exits."""
    # A custom header needs a CORS preflight in the browser, and only the extension's origin is allowed.
    # So an open web page cannot send a request to 127.0.0.1 and stop the server.
    if x_strdub != "1" or (origin and not origin.startswith("chrome-extension://")):
        raise HTTPException(403, "Only the StrDub extension can stop the server")
    log.info("Stop requested by the extension.")
    threading.Timer(0.3, stop_app).start()
    return {"ok": True}


@app.get("/jobs/{video_id}/clips/{uid}")
def clip(video_id: str, uid: int, target: str | None = Query(None, pattern=_LANG)):
    _check(video_id)
    job = _engine().job(video_id, create=False)
    path = job.clip_path(uid, target) if job is not None else None
    if path is None or not path.exists():
        raise HTTPException(404, "No such clip")
    return FileResponse(path, media_type="audio/ogg")
