"""The work engine: one Job per video. A single worker thread works forward from the watched
video's playback position (focus):

    download -> scan (VAD, 90 s blocks) -> transcribe + separate speech + find the speaker
             -> translate -> speak in the speaker's voice -> mix with the background

The audio file is never decoded or scanned as a whole; only the part ahead of the playback position
is processed, as it is needed. So the first wait stays short on long videos too.

What keeps the sync: audio is not captured live, it is prepared ahead on the video's timeline.
Each dubbed clip is pinned to its original sentence's start time. When playback reaches a point
that is not ready, the extension holds the video, so the voice never falls behind the picture.
"""

import bisect
import json
import logging
import re
import shutil
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from . import cache as C
from . import config
from . import tts as T
from . import voice as V
from .asr import SR, Transcriber, Window, speech_windows
from .audio import fade, probe_duration, squeeze_pauses, stretch, trim, write_opus, write_wav
from .source import Source, SourceError, local_source
from .textnorm import fold_case, normalize
from .translate import make_translator

log = logging.getLogger("strdub")

ACTIVE_TIMEOUT = 15.0  # a job not polled for this long is parked
SKIP_PARTIAL = 0.6     # if playback is this far into a sentence, it does not wait for that sentence...
JOIN_LEFT = 1.0        # ...but if it lasts longer than this, it is still voiced: the extension joins midway
SCAN_BACK = 6.0        # scanning starts this far behind the playback position (so a running sentence is not cut)
SCAN_FROM_START = 45.0 # if playback is this close to the start of the video, scanning starts from the beginning
ONSET_SEARCH = 0.6     # Whisper's word times put speech onset ~0.1-0.3 s late: look back this far
OFFSET_SEARCH = 0.6
VERIFY_RETRY = 0.3     # if the dub, transcribed back, has a higher error rate than this, it is made once more
BG_FILL = 1.5          # if the next sentence is this close, the clip's background runs up to it (original stays down)
SCAN_BLOCK = 90.0      # audio scanned at a time (s)
SCAN_OVERLAP = 32.0    # extra audio decoded for a speech window that crosses the block boundary
SIGNATURE = "v10|" + config.PIPELINE_SIGNATURE
# Length-aware translation: if the dub would overrun its time by more than this ratio,
# the translation model is asked for a short, word-limited dubbing translation.
SHORTEN_AT = 1.15
FIT_SPEED = 1.12   # shorten only as much as needed: a slight speed-up closes the rest
SEP_TAIL = 3.0     # audio separated past the end of a window: background for a clip that runs over
SEP_CACHE = 6      # separated windows kept in memory
LEAD_CAP = 60.0    # with several jobs: jobs at least this far ahead count as equal (served in turn)


@dataclass
class Unit:
    id: int
    win: int  # Window.id
    start: float
    end: float
    text: str
    slot: float = 0.0
    tr: str | None = None    # the translation
    status: str = "pending"  # pending | text | ready | empty | error
    dur: float = 0.0         # clip length (a clip with background lasts at least as long as the sentence)
    speed: float = 1.0
    v: int = 0
    spk: int | None = None   # speaker
    bg: bool = False         # whether the clip carries the background audio too
    speech: float = 0.0      # length of the dubbed speech in the clip


class Job:
    def __init__(self, video_id: str):
        self.video_id = video_id
        self.dir = config.CACHE_DIR / video_id
        self.lock = threading.RLock()
        self.state = "queued"  # queued | downloading | running | done | error
        self.error: str | None = None
        self.error_code = ""
        self.title = ""
        self.duration = 0.0
        self.lang: str | None = None if config.SOURCE_LANG == "auto" else config.SOURCE_LANG
        self.windows: list[Window] = []          # sorted by start
        self.scanned: list[list[float]] = []     # scanned ranges, sorted and merged
        self.units: list[Unit] = []              # sorted by start
        self.by_win: dict[int, list[Unit]] = {}
        self.speakers: list[V.Speaker] = []
        self.version = 0
        self.focus = 0.0
        self.last_poll = time.time()
        self._marked = 0.0  # when the cache's "last used" mark was last touched
        self.source: Source | None = None
        self.mode = "dub"  # dub = dubbed voice + subtitles, subs = subtitles only (the last poll decides)
        self.target = config.TARGET_LANG  # the dub language (the last poll decides)
        self._load_cache()

    # ---- state ----
    def touch(self, t: float | None) -> None:
        with self.lock:
            now = self.last_poll = time.time()
            if t is not None and t >= 0:
                self.focus = float(t)
            mark = now - self._marked > 60
            if mark:
                self._marked = now
        if mark:  # an open video must not be removed by the cache clean-up
            C.touch(self.dir)

    def bump(self) -> int:
        self.version += 1
        return self.version

    def first_unscanned(self, p: float) -> float:
        for a, b in self.scanned:
            if a - 1e-3 <= p < b:
                return b
        return p

    def add_scanned(self, a: float, b: float) -> None:
        items = sorted(self.scanned + [[a, b]])
        merged: list[list[float]] = []
        for x, y in items:
            if merged and x <= merged[-1][1] + 0.05:
                merged[-1][1] = max(merged[-1][1], y)
            else:
                merged.append([x, y])
        self.scanned = merged

    def add_windows(self, wins: list[Window]) -> None:
        nid = max((w.id for w in self.windows), default=-1) + 1
        for k, w in enumerate(wins):
            w.id = nid + k
            bisect.insort(self.windows, w, key=lambda x: x.start)

    def add_units(self, wid: int, new: list[Unit]) -> None:
        for u in new:
            bisect.insort(self.units, u, key=lambda x: x.start)
        self.by_win[wid] = new

    def window(self, wid: int) -> Window:
        return next(w for w in self.windows if w.id == wid)

    def set_target(self, lang: str) -> None:
        """Another dub language: the translations and clips are redone. The transcript, the speakers and
        their voice references stay: they do not depend on the language."""
        with self.lock:
            old, self.target = self.target, lang
            v = self.bump()
            for u in self.units:
                u.tr, u.status, u.dur, u.speed, u.speech, u.bg, u.v = None, "pending", 0.0, 1.0, 0.0, False, v
            if self.state == "done":
                self.state = "running"
        shutil.rmtree(self.dir / "clips" / old, ignore_errors=True)
        log.info("[%s] Dub language: %s -> %s", self.video_id, old, lang)

    def waiting(self) -> tuple[str, ...]:
        """Sentence states that do not count as ready yet in this mode."""
        return ("pending",) if self.mode == "subs" else ("pending", "text")

    def horizon(self) -> float:
        """[focus, horizon) is ready; something is missing at horizon.
        If playback catches up with horizon, the extension holds the video."""
        with self.lock:
            if self.state in ("queued", "downloading"):
                return -1.0
            f = self.focus
            waiting = self.waiting()
            p = self.first_unscanned(max(0.0, f - 1.0))
            for w in self.windows:
                if w.end <= f:
                    continue
                if w.start >= p:
                    break
                if not w.done:
                    return max(f, w.start)
                for u in self.by_win.get(w.id, []):
                    if u.status in waiting and (u.start >= f - SKIP_PARTIAL or u.end > f + JOIN_LEFT):
                        return max(f, u.start)
            return self.duration if p >= self.duration - 0.05 else p

    def snapshot(self, since: int) -> dict:
        with self.lock:
            waiting = self.waiting()
            done_u = sum(u.status not in waiting for u in self.units)
            scanned = sum(b - a for a, b in self.scanned)
            return {
                "videoId": self.video_id,
                "state": self.state,
                "error": self.error,
                "errorCode": self.error_code,
                "title": self.title,
                "duration": self.duration,
                "lang": self.lang,
                "target": self.target,
                "version": self.version,
                "focus": self.focus,
                "horizon": self.horizon(),
                "progress": {"units": [done_u, len(self.units)], "scanned": round(scanned, 1)},
                "units": [_unit_json(u) for u in self.units if u.v > since],
            }

    # ---- cache ----
    def _cache_file(self) -> Path:
        return self.dir / "job.json"

    def _load_cache(self) -> None:
        p = self._cache_file()
        if not p.exists():
            self._reset_files()
            return
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if d.get("signature") != SIGNATURE:
                self._reset_files()
                return
            self.title, self.duration, self.lang = d["title"], d["duration"], d["lang"]
            self.target = d.get("target", self.target)
            self.windows = [Window(**w) for w in d["windows"]]
            self.scanned = d["scanned"]
            self.units = [Unit(**u) for u in d["units"]]
            self.speakers = [V.Speaker(**s) for s in d.get("speakers", [])]
            for u in self.units:
                if u.status == "ready" and not self.clip_path(u.id).exists():
                    u.status = "pending"
                u.v = 1
                self.by_win.setdefault(u.win, []).append(u)
            self.version = 1
            self.state = "running"
            path = local_source(self.dir)
            self.source = Source(self.dir, path, self.title, self.duration) if path else None
        except Exception as e:  # broken cache: start over
            log.warning("Could not read the cache (%s): %s", self.video_id, e)
            self.windows, self.scanned, self.units, self.by_win, self.speakers = [], [], [], {}, []
            self._reset_files()

    def _reset_files(self) -> None:
        """When the cache cannot be used, old clips and speaker references go too
        (the downloaded audio is kept)."""
        for sub in ("clips", "voices"):
            shutil.rmtree(self.dir / sub, ignore_errors=True)

    def save(self) -> None:
        with self.lock:
            d = {
                "signature": SIGNATURE,
                "title": self.title, "duration": self.duration, "lang": self.lang, "target": self.target,
                "windows": [asdict(w) for w in self.windows],
                "scanned": self.scanned,
                "units": [asdict(u) for u in self.units],
                "speakers": [asdict(s) for s in self.speakers],
            }
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self._cache_file().with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._cache_file())

    def clip_path(self, uid: int, target: str | None = None) -> Path:
        return self.dir / "clips" / (target or self.target) / f"{uid}.ogg"

    def voice_path(self, sid: int) -> Path:
        return self.dir / "voices" / f"{sid}.wav"

    def speaker(self, sid: int | None) -> V.Speaker | None:
        return self.speakers[sid] if sid is not None and 0 <= sid < len(self.speakers) else None


def _unit_json(u: Unit) -> dict:
    return {"id": u.id, "start": round(u.start, 3), "end": round(u.end, 3), "slot": round(u.slot, 3),
            "text": u.text, "tr": u.tr, "status": u.status, "dur": round(u.dur, 3), "speech": round(u.speech, 3), "bg": u.bg, "spk": u.spk}


class Engine:
    def __init__(self):
        self.jobs: dict[str, Job] = {}
        self.jobs_lock = threading.Lock()
        self.wake = threading.Event()

        t0 = time.time()
        log.info("Settings: %s", config.summary())
        log.info("Loading Whisper (%s)...", config.WHISPER_MODEL)
        self.asr = Transcriber(config.WHISPER_MODEL, config.WHISPER_DEVICE, config.WHISPER_COMPUTE)
        # Whisper checks the dub by transcribing it back, in the dub language (if Whisper knows it).
        self.whisper_langs = set(getattr(self.asr.model, "supported_languages", []))
        # Let the translation model settle on the GPU before the others: if Ollama finds no room,
        # it moves some layers to the CPU and translation slows down.
        self.translator = make_translator(config.TRANSLATOR, config.TRANSLATE_URL, config.TRANSLATE_MODEL,
                                          config.TARGET_LANG, config.TRANSLATE_API_KEY)
        self.translator.ensure_running()
        problem = self.translator.check()
        if problem:
            log.error(problem)
        else:
            log.info("Warming up the translation model (%s)...", config.TRANSLATE_MODEL)
            self.translator.warmup()
        self.tts = T.load(config)
        self.piper: dict[str, T.TTS] = {}  # Piper voices for the languages the main engine does not speak
        self.separator: V.Separator | None = None
        self.encoder: V.SpeakerEncoder | None = None
        if config.SEPARATE:
            try:
                log.info("Loading Demucs (speech / background separation)...")
                self.separator = V.Separator(config.TORCH_DEVICE, config.DEMUCS_MODEL)
            except Exception:
                log.exception("Demucs could not load: the background will not be kept")
        if self.tts.clones and self.separator is not None:
            try:
                log.info("Loading the speaker recognition model (ECAPA)...")
                self.encoder = V.SpeakerEncoder(config.ECAPA_DIR, config.TORCH_DEVICE)
            except Exception:
                log.exception("ECAPA could not load: every speaker gets the same voice")
        self.sep_cache: OrderedDict[tuple[str, int], V.Separated] = OrderedDict()
        log.info("Models ready (%.1f s).%s", time.time() - t0, _vram())

        # Translation and speech run in parallel: the next sentence is translated while one is voiced.
        self.tr_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="strdub-tr")
        self.tr_futures: dict[tuple[str, int], Future] = {}
        self.cps: dict[str, float] = {}  # voice -> characters spoken per second (at speed x1), learned

        # Idle exit: a poll from a playing video or work done counts as activity.
        self.last_activity = time.time()
        self.on_idle = None  # set by the server: exits the app after a long idle time
        self._pruned = 0.0

        self.thread = threading.Thread(target=self._loop, name="strdub-worker", daemon=True)
        self.thread.start()

    # ---- languages ----
    def languages(self) -> list[str]:
        return T.languages(config, self.tts)

    def tts_for(self, lang: str) -> T.TTS:
        """The voice engine for a dub language: the main one if it speaks it, else that language's Piper voice."""
        if T.base_lang(lang) in self.tts.languages:
            return self.tts
        b = T.base_lang(lang)
        if b not in self.piper:
            path = config.piper_voice_for(b)
            log.info("Loading the Piper voice for %s (%s)...", b, path.stem)
            self.piper[b] = T.PiperTTS(path, config.TTS_BASE_SPEED)
        return self.piper[b]

    def whisper_lang(self, lang: str) -> str | None:
        b = T.base_lang(lang)
        return b if b in self.whisper_langs else None

    # ---- API side ----
    def job(self, video_id: str, create: bool = True) -> Job | None:
        with self.jobs_lock:
            j = self.jobs.get(video_id)
            if j is not None and not j.dir.exists() and time.time() - j.last_poll > 60:
                # removed from the cache (clean-up or "Clear cache"): start over
                del self.jobs[video_id]
                j = None
            if j is None and create:
                j = self.jobs[video_id] = Job(video_id)
            return j

    def poll(self, video_id: str, t: float | None, since: int, retry: bool = False, mode: str = "dub",
             play: bool = True, target: str | None = None) -> dict:
        if play:  # the video is playing (or waiting for its dub): the server must not go idle
            self.last_activity = time.time()
        j = self.job(video_id)
        target = target or config.TARGET_LANG
        if target != j.target:
            j.set_target(target)
            for key in list(self.tr_futures):  # a copy: the worker thread changes the dict too
                if key[0] == video_id:
                    self.tr_futures.pop(key, None)
        with j.lock:
            if mode != j.mode:
                j.mode = mode
                # switched to voice on a video finished as subtitles only: voice the rest
                if mode == "dub" and j.state == "done" and any(u.status == "text" for u in j.units):
                    j.state = "running"
                j.bump()
        if retry and j.state == "error":
            with j.lock:
                j.state, j.error, j.error_code = ("running" if j.source else "queued"), None, ""
                j.bump()
        j.touch(t)
        self.wake.set()
        snap = j.snapshot(since)
        # The extension needs this from the first reply: if clips carry the background, the original
        # is not lowered between sentences (or before the first sentence).
        snap["background"] = self.separator is not None
        return snap

    # ---- worker ----
    def _active_job(self) -> Job | None:
        """With several tabs open, the job whose ready part is the shortest way ahead of its playback
        position (the video the viewer is waiting for) goes first; a paused tab that is far ahead
        does not jump the queue."""
        now = time.time()
        with self.jobs_lock:
            cands = [j for j in self.jobs.values()
                     if now - j.last_poll < ACTIVE_TIMEOUT and j.state not in ("done", "error")]
        if len(cands) <= 1:
            return cands[0] if cands else None

        def lead(j: Job) -> float:
            h = j.horizon()
            return 0.0 if h < 0 else min(h - j.focus, LEAD_CAP)

        return min(cands, key=lambda j: (lead(j), -j.last_poll))

    def _loop(self) -> None:
        while True:
            job = self._active_job()
            if job is None:
                self._idle_chores()
                self.wake.wait(0.5)
                self.wake.clear()
                continue
            self.last_activity = time.time()
            try:
                if not self._step(job):
                    with job.lock:
                        job.state = "done"
                        job.bump()
                    job.save()
                    log.info("[%s] Done.", job.video_id)
            except Exception as e:
                log.exception("[%s] Error", job.video_id)
                with job.lock:
                    job.state = "error"
                    job.error = str(e)
                    job.error_code = e.code if isinstance(e, SourceError) else ""
                    job.bump()

    def _idle_chores(self) -> None:
        now = time.time()
        if now - self._pruned > 3600:
            self._pruned = now
            self.prune_cache()
        idle = config.IDLE_EXIT_MIN * 60
        if idle > 0 and self.on_idle is not None and now - self.last_activity > idle:
            log.info("Idle for %g minutes: the server exits and frees the memory "
                     "(the extension starts it again when a dubbed video plays).", config.IDLE_EXIT_MIN)
            cb, self.on_idle = self.on_idle, None
            threading.Thread(target=cb, name="strdub-idle-exit", daemon=True).start()

    def prune_cache(self) -> None:
        try:
            r = C.prune_default()
        except Exception:
            log.exception("Cache clean-up failed")
            return
        if r["removed"]:
            log.info("Cache cleaned: %d videos, %.0f MB freed (%.0f MB, %d videos left).",
                     r["removed"], r["freed"] / 2**20, r["bytes"] / 2**20, r["videos"])
        with self.jobs_lock:  # forget the removed ones in memory too (except open ones)
            for vid, j in list(self.jobs.items()):
                if not j.dir.exists() and time.time() - j.last_poll > 60:
                    del self.jobs[vid]

    def _step(self, job: Job) -> bool:
        """Does one step of work. Returns False when nothing is left to do."""
        if job.state == "queued":
            self._prepare(job)
            return True
        self._ensure_source(job)
        task = self._next_task(job)
        if task is None:
            return False
        kind, arg = task
        if kind == "scan":
            self._scan(job, arg)
        elif kind == "asr":
            self._transcribe(job, arg)
        elif kind == "tr":
            self._translate_only(job, arg)
        else:
            self._dub(job, arg)
        return True

    def _next_task(self, job: Job):
        with job.lock:
            f, dur = job.focus, job.duration
            # 1) forward from the playback position (the running sentence included)
            # Near the start, scan from the beginning: a beginning scanned later would become a
            # separate window and could cut a sentence.
            p = job.first_unscanned(0.0 if f - SCAN_BACK < SCAN_FROM_START else f - SCAN_BACK)
            t = self._work_in(job, f - SCAN_BACK, p, ahead_of=f - SKIP_PARTIAL, focus=f)
            if t:
                return t
            if p < dur - 0.05:
                return ("scan", p)
            # 2) from the start of the video (behind the playback position)
            p0 = job.first_unscanned(0.0)
            t = self._work_in(job, 0.0, p0)
            if t:
                return t
            if p0 < dur - 0.05:
                return ("scan", p0)
            # 3) everything else
            return self._work_in(job, 0.0, 1e12)

    @staticmethod
    def _work_in(job: Job, lo: float, hi: float, ahead_of: float | None = None, focus: float | None = None):
        waiting = job.waiting()
        kind = "tr" if job.mode == "subs" else "dub"
        for w in job.windows:
            if w.end <= lo:
                continue
            if w.start >= hi:
                break
            if not w.done:
                if focus is None or w.end > focus - SKIP_PARTIAL:
                    return ("asr", w.id)
                continue  # entirely behind the playback position: later
            for u in job.by_win.get(w.id, []):
                if u.status not in waiting:
                    continue
                if ahead_of is None or u.start >= ahead_of or (focus is not None and u.end > focus + JOIN_LEFT):
                    return (kind, u.id)
        return None

    def _ensure_source(self, job: Job) -> None:
        src = job.source
        if src is not None and (src.path is not None and src.path.exists() or src.url):
            return
        job.source = Source.open(job.video_id, job.dir)

    def _prepare(self, job: Job) -> None:
        """Gets the video's info; the audio keeps downloading in the background and work starts at once."""
        with job.lock:
            job.state = "downloading"
            job.bump()
        t0 = time.time()
        src = Source.open(job.video_id, job.dir)
        duration = src.duration or (probe_duration(src.path) if src.path else 0.0)
        log.info("[%s] Source ready: %s (%.0f s video, %.1f s%s)", job.video_id, src.title, duration,
                 time.time() - t0, "; audio downloading in the background" if src.downloading else "")
        with job.lock:
            job.source = src
            job.title, job.duration = src.title, duration
            job.state = "running"
            job.bump()
        job.save()

    def _scan(self, job: Job, s: float) -> None:
        t0 = time.time()
        dur = job.duration
        length = min(SCAN_BLOCK + SCAN_OVERLAP, dur - s)
        audio = job.source.decode(SR, s, length)
        wins = speech_windows(audio)
        for w in wins:
            w.start += s
            w.end += s
        with job.lock:
            later = min((a for a, _ in job.scanned if a > s + 1e-3), default=1e12)
            core_end = min(s + SCAN_BLOCK, dur)
            limit = min(core_end, later)
            kept = [w for w in wins if w.start < limit]
            nxt = limit
            if kept and kept[-1].end > limit:
                if later <= core_end:
                    kept[-1].end = later  # ran into an area scanned before: cut
                else:
                    nxt = kept[-1].end    # do not cut speech crossing the boundary; the next scan starts after it
            kept = [w for w in kept if w.end - w.start >= 0.3]
            if s + length >= dur - 0.05 and nxt >= core_end:
                nxt = dur
            job.add_windows(kept)
            job.add_scanned(s, nxt)
            job.bump()
        log.info("[%s] Scanned %s–%s: %d speech windows (%.1f s)",
                 job.video_id, _ts(s), _ts(nxt), len(kept), time.time() - t0)

    def _transcribe(self, job: Job, wid: int) -> None:
        with job.lock:
            w = job.window(wid)
            idx = job.windows.index(w)
            prev = job.by_win.get(job.windows[idx - 1].id, []) if idx > 0 else []
            prompt = prev[-1].text if prev else None
        t0 = time.time()
        audio = job.source.decode(SR, w.start, w.end - w.start)
        sentences, lang = self.asr.transcribe(audio, w.start, job.lang, prompt)
        with job.lock:
            if job.lang is None:
                job.lang = lang
                log.info("[%s] Spoken language: %s", job.video_id, lang)
            idx = job.windows.index(w)
            after = job.first_unscanned(w.end)
            if idx + 1 < len(job.windows):
                after = min(after, job.windows[idx + 1].start)
            after = min(after, job.duration or after)
            uid = max((u.id for u in job.units), default=-1) + 1
            new = []
            for k, s in enumerate(sentences):
                limit = sentences[k + 1].start if k + 1 < len(sentences) else after
                slot = max(min(limit, s.end + config.SLOT_TAIL) - s.start, s.end - s.start)
                new.append(Unit(id=uid + k, win=wid, start=s.start, end=s.end, text=s.text, slot=slot))
            before = [u for u in job.units if u.end <= w.start + 0.05]
            prev_spk = before[-1].spk if before else None
            floor = before[-1].end if before else 0.0
        t1 = time.time()
        # Speaker and reference audio use Whisper's bounds: widened bounds would mix the neighbouring
        # speaker or laughter into the reference. Widening is only for timing (the clip, lowering the original).
        spk_log = self._analyze(job, w, new, prev_spk) if new else ""
        sep = self._separated(job, w) if new else None
        if sep is not None:
            _refine_bounds(sep, new, max(floor, sep.t0), after)
            for k, u in enumerate(new):
                limit = new[k + 1].start if k + 1 < len(new) else after
                u.slot = max(min(limit, u.end + config.SLOT_TAIL) - u.start, u.end - u.start)
        with job.lock:
            v = job.bump()
            for u in new:
                u.v = v
            job.add_units(wid, new)
            w.done = True
        log.info("[%s] Transcribed the %s window: %d sentences (%.1f s, separation/speakers %.1f s)%s",
                 job.video_id, _ts(w.start), len(new), t1 - t0, time.time() - t1, spk_log)
        job.save()

    # ---- speech separation and speakers ----
    def _separated(self, job: Job, w: Window) -> V.Separated | None:
        """The window's speech / background split (kept in memory, recomputed when needed)."""
        if self.separator is None:
            return None
        key = (job.video_id, w.id)
        sep = self.sep_cache.get(key)
        if sep is not None:
            self.sep_cache.move_to_end(key)
            return sep
        a = max(0.0, w.start - 0.3)
        b = w.end + SEP_TAIL
        if job.duration:
            b = min(b, job.duration)
        stereo = job.source.decode(V.SEP_SR, a, max(0.5, b - a), channels=2)
        sep = self.separator(stereo, a)
        self.sep_cache[key] = sep
        while len(self.sep_cache) > SEP_CACHE:
            self.sep_cache.popitem(last=False)
        return sep

    def _analyze(self, job: Job, w: Window, units: list[Unit], prev_spk: int | None) -> str:
        """Separates the speech, links each sentence to a speaker and collects reference audio."""
        sep = self._separated(job, w)
        if sep is None or self.encoder is None:
            return ""
        for u in units:
            a, b = u.start + 0.05, u.end - 0.05
            seg = sep.span(a, b - a, "vocals") if b - a >= V.MIN_EMB else None
            if seg is None or float(np.sqrt(np.mean(seg ** 2))) < 1e-3:
                u.spk = prev_spk
                continue
            sp, sim = V.assign(job.speakers, self.encoder.embed(seg, V.SEP_SR), config.SPEAKER_THRESHOLD)
            u.spk = prev_spk = sp.id
            if sim >= V.REF_PURE and sp.f0_n < 1500:
                sp.add_f0(*V.pitch(seg, V.SEP_SR))
            if (not sp.locked and V.REF_UNIT[0] <= u.end - u.start <= V.REF_UNIT[1]
                    and (sim >= V.REF_PURE or sp.ref_dur == 0) and self._clean(sep, a, b, seg)):
                self._add_ref(job, sp, seg)
        return "  speakers: " + "".join("-" if u.spk is None else str(u.spk) for u in units)

    @staticmethod
    def _clean(sep: V.Separated, a: float, b: float, seg: np.ndarray) -> bool:
        """Only clean pieces go into a reference: enough dynamic range (no noise, no echo) and a
        background (music, crowd) that is weak next to the speech."""
        if V.dynamic_range(seg, V.SEP_SR) < V.REF_DR_MIN:
            return False
        bg = sep.span(a, b - a, "bg").mean(0)
        return float(np.sqrt(np.mean(bg ** 2))) <= V.REF_BG_MAX * max(1e-6, V.active_rms(seg, V.SEP_SR))

    def _add_ref(self, job: Job, sp: V.Speaker, seg: np.ndarray) -> None:
        import soundfile as sf

        y = V.resample(seg, V.SEP_SR, V.REF_SR)
        d = y.size / V.REF_SR
        if sp.ref_dur + d > V.REF_UNIT[1] + 0.5:
            return
        y = y / max(1e-4, float(np.abs(y).max())) * 0.9
        path = job.voice_path(sp.id)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            old, _ = sf.read(str(path), dtype="float32")
            y = np.concatenate([old, np.zeros(int(0.15 * V.REF_SR), np.float32), y])
        write_wav(path, y, V.REF_SR)
        sp.ref_dur += d
        sp.locked = sp.ref_dur >= V.REF_LOCK

    def _voice(self, job: Job, u: Unit, tts: T.TTS) -> Path | str | None:
        """Whose voice reads the sentence: the speaker's own (a clone) if their reference is clean
        enough; otherwise a built-in studio voice picked by pitch (female/male); if the speaker is
        unknown, the voice of whoever speaks most; failing that, the engine's default voice (None)."""
        if not tts.clones:
            return None
        sp = job.speaker(u.spk)
        ready = [s for s in job.speakers if s.ref_dur >= V.REF_READY]
        if sp is None:
            return job.voice_path(max(ready, key=lambda s: s.n).id) if ready else None
        if sp.ref_dur >= V.REF_READY:
            return job.voice_path(sp.id)
        g = sp.gender()
        # Noisy short sentences are often a piece of a known speaker (taken for a separate one): use a
        # ready clone that sounds alike and does not contradict the gender, so the voice does not change
        # every sentence.
        if ready:
            best = max(ready, key=lambda s: float(s.unit() @ sp.unit()))
            if float(best.unit() @ sp.unit()) >= V.NEAR_SIM and (g is None or best.gender() in (None, g)):
                return job.voice_path(best.id)
        if g is None:
            return None
        # Built-in studio voice: established speakers each get their own in turn; fragments share the first.
        peers = [s for s in job.speakers
                 if s.n >= V.STUDIO_PEER_N and s.ref_dur < V.REF_READY and s.gender() == g]
        idx = next((i for i, s in enumerate(peers) if s.id == sp.id), 0)
        return V.STUDIO[g][idx % len(V.STUDIO[g])]

    def _mix(self, job: Job, u: Unit, x: np.ndarray, sr: int) -> tuple[np.ndarray, int, bool]:
        """Mixes the dub with the sentence's background (music, ambience). The clip lasts at least as
        long as the original sentence: for that time the extension lowers the original all the way."""
        with job.lock:
            w = job.window(u.win)
            nxt = [x2.start for x2 in job.units if x2.start > u.start + 0.01][:1]
            nxt += [w2.start for w2 in job.windows if w2.id != u.win and w2.start > u.start + 0.01][:1]
        next_start = min(nxt) if nxt else None
        sep = self._separated(job, w)
        if sep is None:
            return x, sr, False
        y = V.resample(x, sr, V.SEP_SR)
        orig = sep.span(u.start, u.end - u.start, "vocals")
        r_o, r_t = V.active_rms(orig, V.SEP_SR), V.active_rms(y, V.SEP_SR)
        if r_o > 1e-3 and r_t > 1e-3:  # keep the speech level as in the original
            y = y * float(np.clip(r_o / r_t, 0.5, 2.0))
        length = max(y.size / V.SEP_SR, u.end - u.start) + 0.05
        if next_start is not None and 0 < next_start - (u.start + length) < BG_FILL:
            # A short gap to the next sentence: the background runs in the clip up to it, so the
            # extension does not bring the original up in between (that would let the next sentence's
            # first syllable through).
            cover = sep.t0 + sep.bg.shape[-1] / V.SEP_SR - u.start - 0.02
            length = max(length, min(next_start - u.start + 0.1, cover))
        out = fade(sep.span(u.start, length, "bg"), V.SEP_SR, 0.04, 0.08)
        out[:, : y.size] += y[None, :]
        peak = float(np.abs(out).max())
        if peak > 0.99:
            out *= 0.99 / peak
        return out, V.SEP_SR, True

    # ---- translation ----
    def _translation(self, job: Job, u: Unit, lang: str) -> str:
        fut = self.tr_futures.pop((job.video_id, lang, u.id), None)
        if fut is not None:
            try:
                return fut.result()
            except Exception:
                pass  # the prefetch failed: try again below
        return self.translator.translate(u.text, job.lang or "en", target=lang)

    def _prefetch_translation(self, job: Job, after: Unit, lang: str) -> None:
        """Starts translating the next pending sentence in the background."""
        with job.lock:
            nxt = next((x for x in job.units if x.start > after.start and x.status == "pending"), None)
            if nxt is None:
                return
            key, text, src = (job.video_id, lang, nxt.id), nxt.text, job.lang or "en"
        if key in self.tr_futures:
            return
        while len(self.tr_futures) >= 4:  # if playback jumped, old prefetches go unused
            self.tr_futures.pop(next(iter(self.tr_futures)))
        self.tr_futures[key] = self.tr_pool.submit(self.translator.translate, text, src, None, lang)

    def _shorten(self, job: Job, text: str, tr: str, est: float, goal: float, lang: str) -> str | None:
        """Asks for a word-limited short translation when the dub will not fit the goal time."""
        words = len(tr.split())
        n = max(2, int(words * goal * FIT_SPEED / est))
        if n >= words:
            return None
        short = self.translator.translate(text, job.lang or "en", max_words=n, target=lang)
        if short and len(normalize(short, lang)) < len(normalize(tr, lang)) * 0.95:
            return short
        return None

    # ---- speech ----
    def _learn_cps(self, key: str, base: str, cps: float) -> None:
        for k in (key, base):  # per voice, and the engine's mean in that language
            old = self.cps.get(k)
            self.cps[k] = cps if old is None else old * 0.8 + cps * 0.2

    def _synth(self, text: str, speed: float, voice: Path | str | None, tts: T.TTS,
               lang: str) -> tuple[np.ndarray, int]:
        x, sr = tts.synth(text, lang, speed=speed, voice=voice)
        x = squeeze_pauses(trim(x, sr), sr)
        wl = self.whisper_lang(lang)
        if tts.cheap or x.size < 0.3 * sr or wl is None:
            return x, sr
        # A cloning model now and then swallows a word, makes one up or adds one at the end ("Wow."):
        # transcribe it back with Whisper and check.
        x, err = self._verify(text, x, sr, lang, wl)
        if err > VERIFY_RETRY:
            x2, sr2 = tts.synth(text, lang, speed=speed, voice=voice)
            x2, err2 = self._verify(text, squeeze_pauses(trim(x2, sr2), sr2), sr2, lang, wl)
            log.info("    speech check: %.0f%% errors, made again: %.0f%%", 100 * err, 100 * err2)
            if err2 < err:
                x = x2
        return x, sr

    def _verify(self, text: str, x: np.ndarray, sr: int, lang: str, wl: str) -> tuple[np.ndarray, float]:
        """(the audio with extra words appended at the end cut off, character error rate)"""
        segs, _ = self.asr.model.transcribe(V.resample(x, sr, 16000), language=wl, beam_size=1,
                                            word_timestamps=True, condition_on_previous_text=False,
                                            vad_filter=False)
        ref, hyp, ends = _words(text, lang), [], []
        for sg in segs:
            for w in sg.words or []:
                for tok in _words(w.word, lang):
                    hyp.append(tok)
                    ends.append(w.end)
        if not ref or not hyp:
            return x, 1.0 if ref else 0.0
        last = max((i for i, h in enumerate(hyp) if _cer(h, ref[-1]) <= 0.34), default=None)
        if (last is not None and len(hyp) - 4 <= last < len(hyp) - 1
                and _cer(" ".join(hyp[: last + 1]), " ".join(ref)) <= 0.25):
            cut = ends[last] + 0.12
            if cut < x.size / sr - 0.15:
                x = x[: int(cut * sr)].copy()
                n = min(x.size, int(0.03 * sr))
                x[x.size - n:] *= np.linspace(1.0, 0.0, n, dtype=np.float32)
                hyp = hyp[: last + 1]
        return x, _cer(" ".join(hyp), " ".join(ref))

    def _translate_only(self, job: Job, uid: int) -> None:
        """Subtitles-only mode: the sentence is translated, not voiced (switching to voice reuses it)."""
        with job.lock:
            u = next(x for x in job.units if x.id == uid)
            lang = job.target
        t0 = time.time()
        tr = self._translation(job, u, lang)
        self._prefetch_translation(job, u, lang)
        with job.lock:
            if job.target != lang:  # the dub language changed meanwhile: this translation is not wanted
                return
            u.tr, u.status = tr, ("text" if tr else "empty")
            u.v = job.bump()
        log.info("[%s] %s  %s  ->  %s  (subtitles, translation %.2fs)", job.video_id, _ts(u.start), u.text[:50],
                 (tr or "")[:60], time.time() - t0)
        if uid % 10 == 0:
            job.save()

    def _dub(self, job: Job, uid: int) -> None:
        with job.lock:
            u = next(x for x in job.units if x.id == uid)
            text, slot, lang = u.text, u.slot, job.target
            have = u.tr if u.status == "text" else None  # translated earlier in subtitles mode
        tts = self.tts_for(lang)
        t0 = time.time()
        tr = have if have is not None else self._translation(job, u, lang)
        self._prefetch_translation(job, u, lang)
        t1 = time.time()
        status, dur, speech, speed, short, again, bg = "empty", 0.0, 0.0, 1.0, False, False, False
        vname = "-"
        if tr:
            target = slot * 0.95
            voice = self._voice(job, u, tts)
            vname = ("clone" if isinstance(voice, Path) else voice) if voice else "default"
            base = f"{tts.name}:{lang}"
            key = f"{base}:{voice.stem if isinstance(voice, Path) else (voice or '-')}"
            spoken = normalize(tr, lang)  # subtitles keep the digits; the voice gets words
            # 1) If the speaking rate is known, a dub that will not fit is caught before synthesis.
            cps = self.cps.get(key) or self.cps.get(base)
            est = len(spoken) / cps if cps else None
            if est and target > 0 and est > target * SHORTEN_AT:
                s2 = self._shorten(job, text, tr, est, target, lang)
                if s2:
                    tr, spoken, short = s2, normalize(s2, lang), True
                    est = len(spoken) / cps
            # If synthesizing again is expensive (XTTS), the needed speed is chosen up front.
            if not tts.cheap and est and target > 0:
                speed = min(max(1.0, est / target), config.MAX_NATIVE_SPEED)
            x, sr = self._synth(spoken, speed, voice, tts, lang)
            # The cloning model rarely babbles (long silence, repeats): if far longer than expected, once more.
            if est and x.size / sr > max(2.2 * est / speed, est / speed + 2.5):
                x, sr = self._synth(spoken, speed, voice, tts, lang)
                again = True
            if x.size > 0.3 * sr:
                self._learn_cps(key, base, len(spoken) / (x.size / sr * speed))
            need = (x.size / sr) / target if target > 0 else 1.0
            # 2) If the estimate missed, shorten once more.
            if need > SHORTEN_AT and not short:
                s2 = self._shorten(job, text, tr, x.size / sr, target, lang)
                if s2:
                    ratio = len(normalize(s2, lang)) / max(1, len(spoken))
                    tr, spoken, short = s2, normalize(s2, lang), True
                    if not tts.cheap:
                        speed = min(max(1.0, speed * need * ratio), config.MAX_NATIVE_SPEED)
                    x, sr = self._synth(spoken, speed, voice, tts, lang)
                    need = (x.size / sr) / target
            # 3) Close the rest first with natural speed (cheap engines only), then by stretching with the pitch kept.
            if need > 1.03 and tts.cheap:
                speed = min(need, config.MAX_NATIVE_SPEED)
                x, sr = self._synth(spoken, speed, voice, tts, lang)
                need = (x.size / sr) / target
            if need > 1.02:
                st = min(need, config.MAX_STRETCH)
                x = stretch(x, sr, st)
                speed *= st
            if x.size:
                speech = x.size / sr
                clip, csr, bg = self._mix(job, u, x, sr)
                path = job.clip_path(uid, lang)
                path.parent.mkdir(parents=True, exist_ok=True)
                write_opus(path, clip, csr, "128k" if bg else "64k")
                status, dur = "ready", clip.shape[-1] / csr
        with job.lock:
            if job.target != lang:  # the dub language changed meanwhile: this clip is not wanted
                job.clip_path(uid, lang).unlink(missing_ok=True)
                return
            u.tr, u.status, u.dur, u.speed, u.speech, u.bg = tr, status, dur, speed, speech, bg
            u.v = job.bump()
        log.info("[%s] %s S%s  %s  ->  %s  (%s, translation %.2fs, speech %.2fs, speed x%.2f%s%s%s)",
                 job.video_id, _ts(u.start), "-" if u.spk is None else u.spk, text[:50], (tr or "")[:60], vname,
                 t1 - t0, time.time() - t1, speed, "  SHORTENED" if short else "", "  AGAIN" if again else "",
                 "  OVERRUNS" if speech > slot else "")
        if uid % 10 == 0:
            job.save()


def _words(s: str, lang: str) -> list[str]:
    s = fold_case(normalize(s, lang), lang)
    return re.sub(r"[^\w ]+", " ", s).split()


def _cer(a: str, b: str) -> float:
    """Character error rate of a against b."""
    if not b:
        return 0.0 if not a else 1.0
    prev = list(range(len(a) + 1))
    for i, cb in enumerate(b, 1):
        cur = [i]
        for j, ca in enumerate(a, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] / len(b)


def _envelope(x: np.ndarray, sr: int, hop: float) -> np.ndarray:
    n = int(sr * hop)
    m = x.size // n
    if m == 0:
        return np.zeros(0, np.float32)
    e = np.sqrt(np.mean(x[: m * n].reshape(m, n) ** 2, axis=1))
    return np.convolve(e, np.ones(3) / 3, mode="same")  # 30 ms: consonant closures must not split speech


def _refine_bounds(sep: V.Separated, units: list[Unit], floor: float, ceil: float) -> None:
    """Widens sentence bounds to the real start and end of speech, by the energy of the separated
    speech (it only widens). If Whisper reports the start late, the extension keeps the original up
    until the dub starts and the first syllable of the original is heard."""
    hop, max_gap = 0.01, 6  # silence longer than 60 ms is the edge of speech
    for k, u in enumerate(units):
        nxt = units[k + 1].start if k + 1 < len(units) else ceil
        lo = max(floor + 0.02, u.start - ONSET_SEARCH)
        hi = min(nxt - 0.05, u.end + OFFSET_SEARCH)
        if hi - lo < 0.2 or u.start <= lo and u.end >= hi:
            floor = max(floor, u.end)
            continue
        env = _envelope(sep.span(lo, hi - lo, "vocals"), V.SEP_SR, hop)
        si = min(max(int(round((u.start - lo) / hop)), 0), env.size - 1)
        ei = min(max(int(round((u.end - lo) / hop)), si + 1), env.size)
        body = env[si:ei]
        if body.size >= 5:
            th = max(0.12 * float(np.percentile(body, 90)), 1e-4)
            i, gap = si, 0
            for j in range(si - 1, -1, -1):
                if env[j] >= th:
                    i, gap = j, 0
                elif (gap := gap + 1) > max_gap:
                    break
            e, gap = ei - 1, 0
            for j in range(ei, env.size):
                if env[j] >= th:
                    e, gap = j, 0
                elif (gap := gap + 1) > max_gap:
                    break
            u.start = min(u.start, max(lo, lo + i * hop - 0.02))
            u.end = max(u.end, min(hi, lo + (e + 1) * hop + 0.02))
        floor = max(floor, u.end)


def _ts(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


def _vram() -> str:
    try:
        import torch

        if torch.cuda.is_available():
            free, total = torch.cuda.mem_get_info()
            return (f" GPU memory: {(total - free) / 2**30:.1f} / {total / 2**30:.1f} GB used "
                    f"(PyTorch {torch.cuda.memory_allocated() / 2**30:.1f} GB)")
    except Exception:
        pass
    return ""
