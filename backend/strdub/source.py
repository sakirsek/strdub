"""The video's audio. Nothing waits for the download to finish:

  * yt-dlp downloads the audio file in the background (source.<ext>.part grows from start to end;
    an hour-long video takes ~8 s);
  * a range that is already downloaded is read from the partial file right away (the start of the
    video arrives within the first second);
  * otherwise the reader waits for the download to get there; if the download stops, the range is
    read straight from the YouTube stream as a last resort (seeking in the stream is slow: 30 s of
    audio takes ~20 s).
"""

import logging
import subprocess
import threading
import time
from pathlib import Path

import numpy as np
import yt_dlp

from .audio import decode

log = logging.getLogger("strdub")

# The original-language audio track (not YouTube's automatic dubbed tracks), in the best quality:
# the background is separated from this file and mixed into the clips, so quality matters.
AUDIO_FORMAT = "bestaudio[acodec=opus]/bestaudio/best"
_TEMP_SUFFIXES = (".part", ".ytdl", ".tmp")
WAIT_DOWNLOAD = 90.0  # how long to wait at most for the download to reach the wanted range
# YouTube sometimes takes an IP for a bot for a short while and asks to sign in ("Sign in to confirm
# you're not a bot"); on 2026-12-07 this cleared by itself in under 2 minutes. So retry after these
# waits (s) before giving up.
BOT_RETRY_WAITS = (20.0, 40.0, 60.0)
BOT_MESSAGE = ("YouTube took this connection for a bot for a while and asked to sign in. "
               "This usually passes in a few minutes: reload the page and try again a little later.")


class SourceError(Exception):
    def __init__(self, message: str, code: str = ""):
        super().__init__(message)
        self.code = code  # the extension shows its own text for known codes


def local_source(out_dir: Path) -> Path | None:
    """The fully downloaded audio file, if there is one."""
    for p in sorted(out_dir.glob("source.*")):
        if not p.name.endswith(_TEMP_SUFFIXES):
            return p
    return None


def _ydl_opts(out_dir: Path) -> dict:
    return {
        "format": AUDIO_FORMAT,
        "outtmpl": str(out_dir / "source.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "js_runtimes": {"deno": {}, "node": {}},
    }


class Source:
    def __init__(self, out_dir: Path, path: Path | None = None, title: str = "", duration: float = 0.0):
        self.dir = out_dir
        self.path = path              # complete local file
        self.title = title
        self.duration = duration
        self.url: str | None = None   # stream URL (valid for a few hours)
        self.headers: dict = {}
        self.size = 0                 # expected file size (bytes)
        self.part: Path | None = None
        self._thread: threading.Thread | None = None

    # ---- opening ----
    @classmethod
    def open(cls, video_id: str, out_dir: Path) -> "Source":
        """Gets the video's info and starts the download in the background; does not wait for it."""
        out_dir.mkdir(parents=True, exist_ok=True)
        url = f"https://www.youtube.com/watch?v={video_id}"
        waits = list(BOT_RETRY_WAITS)
        while True:
            ydl = yt_dlp.YoutubeDL(_ydl_opts(out_dir))
            try:
                info = ydl.extract_info(url, download=False)
                break
            except yt_dlp.utils.DownloadError as e:
                ydl.close()
                msg = str(e)
                if "not a bot" not in msg:
                    raise SourceError(msg.replace("ERROR: ", "")) from e
                if not waits:
                    raise SourceError(BOT_MESSAGE, "youtube_bot") from e
                wait = waits.pop(0)
                log.warning("[%s] YouTube asked for a bot check; retrying in %.0f s.", video_id, wait)
                time.sleep(wait)
        if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
            ydl.close()
            raise SourceError("Live streams are not supported yet.", "live_unsupported")
        src = cls(out_dir, local_source(out_dir), info.get("title") or "", float(info.get("duration") or 0.0))
        if src.path is not None:
            ydl.close()
            return src
        src.url = info.get("url")
        src.headers = dict(info.get("http_headers") or {})
        src.size = int(info.get("filesize") or info.get("filesize_approx") or 0)
        src.part = Path(ydl.prepare_filename(info) + ".part")
        src._thread = threading.Thread(target=src._download, args=(ydl, info), name="strdub-download", daemon=True)
        src._thread.start()
        return src

    def _download(self, ydl, info) -> None:
        try:
            with ydl:
                res = ydl.process_ie_result(info, download=True)
            path = Path(res["requested_downloads"][0]["filepath"])
            if path.exists():
                self.path = path
                log.info("Audio downloaded: %s (%.1f MB)", path.name, path.stat().st_size / 2**20)
        except Exception as e:
            # On Windows yt-dlp cannot rename the partial file while it is being read; if the file is
            # complete, rename it here. If not, reading goes on from the partial file / the stream.
            if not self._finish_part():
                log.warning("Audio download failed, reading from the stream instead: %s", e)

    def _finish_part(self) -> bool:
        if not (self.part and self.size and self.part.exists() and self.part.stat().st_size >= self.size):
            return False
        final = self.part.with_suffix("")
        for _ in range(50):
            try:
                self.part.replace(final)
                self.path = final
                log.info("Audio downloaded: %s (%.1f MB)", final.name, final.stat().st_size / 2**20)
                return True
            except OSError:
                time.sleep(0.2)
        return False

    @property
    def downloading(self) -> bool:
        return self.path is None and self._thread is not None and self._thread.is_alive()

    # ---- reading ----
    def _covered(self, end: float) -> bool:
        """Whether [0, end] is in the partial file (the audio bitrate is taken as near constant)."""
        if not (self.part and self.size and self.duration):
            return False
        try:
            have = self.part.stat().st_size
        except OSError:
            return False
        need = self.size * min(1.0, end / self.duration + 0.02) + 256 * 1024
        return have >= min(need, self.size)

    def decode(self, sr: int, start: float, duration: float, channels: int = 1) -> np.ndarray:
        if self.duration:
            duration = max(0.0, min(duration, self.duration - start))
        want = int(duration * sr * 0.98)
        deadline = time.time() + WAIT_DOWNLOAD
        while True:
            if self.path is not None:
                return decode(self.path, sr, start, duration, channels)
            if self._covered(start + duration):
                try:
                    x = decode(self.part, sr, start, duration, channels)
                    if x.shape[-1] >= want:
                        return x
                except subprocess.CalledProcessError:
                    pass
            if not self.downloading or time.time() > deadline:
                break
            time.sleep(0.2)
        if self.path is not None:
            return decode(self.path, sr, start, duration, channels)
        if not self.url:
            raise SourceError("No audio source")
        log.info("Reading audio from the stream (%.0f–%.0f s)", start, start + duration)
        return decode(self.url, sr, start, duration, channels, headers=self.headers)
