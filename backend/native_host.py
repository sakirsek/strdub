"""Chrome native messaging launcher: the StrDub extension starts the server through this script.

Chrome runs it through native_host.cmd in a hidden console. It reads one message, answers and exits;
the server (the tray app) keeps running on its own.
Registration: native_host_install.py (this user only, HKCU).
"""

import json
import os
import socket
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # runs with -I: add the strdub package by hand (light modules only)

from strdub import config  # noqa: E402  (standard library only)


def read_message() -> dict | None:
    raw = sys.stdin.buffer.read(4)
    if len(raw) < 4:
        return None
    n = struct.unpack("<I", raw)[0]
    return json.loads(sys.stdin.buffer.read(n).decode("utf-8"))


def send(obj: dict) -> None:
    b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    sys.stdout.buffer.write(struct.pack("<I", len(b)) + b)
    sys.stdout.buffer.flush()


def running() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex((config.HOST, config.PORT)) == 0


def start() -> dict:
    if running():
        return {"ok": True, "already": True}
    pyw = HERE / ".venv" / "Scripts" / "pythonw.exe"
    if not pyw.exists():
        return {"ok": False, "code": "no_venv",
                "error": "The Python environment is not installed: run StrDub.cmd once first."}
    args = [str(pyw), str(HERE / "strdub_tray.pyw")]
    io = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        # Chrome may put the launcher in a job object: the server must not close with it.
        subprocess.Popen(args, cwd=HERE, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB,
                         close_fds=True, **io)
    except OSError:
        subprocess.Popen(args, cwd=HERE, creationflags=flags, close_fds=True, **io)
    return {"ok": True}


def main() -> None:
    if sys.platform == "win32":
        import msvcrt

        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
    msg = read_message() or {}
    cmd = msg.get("cmd")
    try:
        if cmd == "start":
            send(start())
        elif cmd == "status":
            send({"ok": True, "running": running()})
        elif cmd in ("cache-usage", "cache-prune", "cache-clear"):
            # Cache work runs while the server is stopped too (no models are loaded).
            from strdub import cache

            if cmd == "cache-usage":
                r = cache.usage(config.CACHE_DIR)
            elif cmd == "cache-prune":
                r = cache.prune_default()
            else:
                r = cache.clear(config.CACHE_DIR)
            send({"ok": True, **r, "max_mb": config.CACHE_MAX_MB, "max_hours": config.CACHE_MAX_HOURS})
        else:
            send({"ok": False, "error": f"Unknown command: {cmd}"})
    except Exception as e:  # the extension shows the error to the user
        send({"ok": False, "error": str(e)})


if __name__ == "__main__":
    main()
