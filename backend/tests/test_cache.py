import os
import time

from strdub import cache


def make(root, vid, age_h, mb):
    d = root / vid
    d.mkdir(parents=True)
    (d / "source.opus").write_bytes(b"\0" * int(mb * 2**20))
    (d / cache.MARK).touch()
    t = time.time() - age_h * 3600
    os.utime(d / cache.MARK, (t, t))
    return d


def test_prune_by_age_and_size(tmp_path):
    old = make(tmp_path, "aaaaaaaaaaa", 30, 1)
    big1 = make(tmp_path, "bbbbbbbbbbb", 5, 2)
    big2 = make(tmp_path, "ccccccccccc", 1, 2)
    open_now = make(tmp_path, "ddddddddddd", 0, 2)
    (tmp_path / "logs").mkdir()
    r = cache.prune(tmp_path, max_bytes=4.5 * 2**20, max_age=24 * 3600)
    assert not old.exists()          # too old
    assert not big1.exists()         # least recently used, over the size cap
    assert big2.exists() and open_now.exists()
    assert (tmp_path / "logs").exists()
    assert r["removed"] == 2 and r["videos"] == 2


def test_clear_keeps_open_video(tmp_path):
    make(tmp_path, "aaaaaaaaaaa", 2, 1)
    keep = make(tmp_path, "bbbbbbbbbbb", 0, 1)
    r = cache.clear(tmp_path)
    assert r == {**r, "removed": 1, "kept": 1, "videos": 1}
    assert keep.exists()
