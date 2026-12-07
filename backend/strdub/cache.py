"""Cache clean-up: downloaded audio and dubbed clips (cache/<video id>/).

Rules (config):
- A video is deleted CACHE_MAX_HOURS hours after it was last used.
- Past CACHE_MAX_MB in total, videos are deleted starting with the least recently used.
- A video used in the last IN_USE seconds (the one open right now) is never deleted.

Uses only the standard library: native_host.py calls it without loading any model, also while the
server is stopped (the extension's hourly clean-up and its "Clear cache" button).
"""

import os
import re
import shutil
import time
from pathlib import Path

VID = re.compile(r"^[A-Za-z0-9_-]{11}$")
MARK = ".used"    # touched (once a minute) while the video is open: its last-used time
IN_USE = 600.0    # a video used within this many seconds counts as open and is never deleted


def touch(d: Path) -> None:
    try:
        d.mkdir(parents=True, exist_ok=True)
        (d / MARK).touch()
    except OSError:
        pass


def last_used(d: Path) -> float:
    for p in (d / MARK, d):
        try:
            return p.stat().st_mtime
        except OSError:
            continue
    return 0.0


def dir_size(d: Path) -> int:
    n = 0
    for root, _dirs, files in os.walk(d):
        for f in files:
            try:
                n += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return n


def entries(root: Path) -> list[tuple[Path, float, int]]:
    """(folder, last used, size), least recently used first."""
    if not root.is_dir():
        return []
    out = [(d, last_used(d), dir_size(d)) for d in root.iterdir() if d.is_dir() and VID.match(d.name)]
    return sorted(out, key=lambda e: e[1])


def usage(root: Path) -> dict:
    e = entries(root)
    return {"bytes": sum(s for _, _, s in e), "videos": len(e)}


def _remove(d: Path) -> bool:
    shutil.rmtree(d, ignore_errors=True)
    return not d.exists()


def prune(root: Path, max_bytes: float, max_age: float, in_use: float = IN_USE) -> dict:
    """Deletes by the rules; returns {removed videos, freed bytes, remaining bytes, remaining videos}."""
    now = time.time()
    removed = freed = 0
    keep = []
    for d, used, size in entries(root):
        idle = now - used
        if idle > max_age and idle > in_use and _remove(d):
            removed, freed = removed + 1, freed + size
        else:
            keep.append((d, used, size))
    total = sum(s for _, _, s in keep)
    left = len(keep)
    for d, used, size in keep:  # least recently used first
        if total <= max_bytes:
            break
        if now - used > in_use and _remove(d):
            removed, freed, total, left = removed + 1, freed + size, total - size, left - 1
    return {"removed": removed, "freed": freed, "bytes": total, "videos": left}


def clear(root: Path, in_use: float = 120.0) -> dict:
    """"Clear cache": deletes everything but the video open right now."""
    now = time.time()
    removed = freed = kept = 0
    for d, used, size in entries(root):
        if now - used <= in_use:
            kept += 1
        elif _remove(d):
            removed, freed = removed + 1, freed + size
        else:
            kept += 1
    u = usage(root)
    return {"removed": removed, "freed": freed, "kept": kept, **u}


def prune_default() -> dict:
    from . import config

    return prune(config.CACHE_DIR, config.CACHE_MAX_MB * 2**20, config.CACHE_MAX_HOURS * 3600)
