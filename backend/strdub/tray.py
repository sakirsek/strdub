"""System tray app: runs the server without a console window.

Start: StrDub.cmd (or backend\\.venv\\Scripts\\pythonw.exe backend\\strdub_tray.pyw)

Tray icon: grey = models loading, amber = ready, coral = a problem.
Menu: status, "Start with Windows" (the user turns it on; it writes a single value to their own
HKCU\\...\\Run key), settings file, cache folder, log, quit. The menu follows the Windows display
language (English or Turkish).
"""

import logging
import logging.handlers
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("CT2_CUDA_CACHING_ALLOCATOR_CONFIG", "4,3,12,134217728")


def _hide_child_consoles() -> None:
    """pythonw has no console, so every console program it starts (ffmpeg, node...) would flash its own
    terminal window. Run them all without a window, those started by libraries included."""
    if sys.platform != "win32":
        return
    orig = subprocess.Popen.__init__

    def init(self, *args, **kwargs):
        if not kwargs.get("creationflags"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        orig(self, *args, **kwargs)

    subprocess.Popen.__init__ = init


_hide_child_consoles()

from .gpu import add_cuda_dlls  # noqa: E402

add_cuda_dlls()

from . import config  # noqa: E402

LOG_DIR = config.ROOT / "logs"
LAUNCHER = config.ROOT / "strdub_tray.pyw"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "StrDub"

AMBER = (240, 180, 90)
GREY = (120, 118, 114)
CORAL = (239, 125, 106)

log = logging.getLogger("strdub")

STRINGS = {
    "en": {
        "loading": "Loading models…",
        "ready": "Ready · {0}",
        "problem": "Problem: {0}",
        "stopped": "Server stopped — see the log",
        "autostart": "Start with Windows",
        "settings": "Open settings (restart to apply)",
        "cache": "Open cache folder",
        "log": "Open log",
        "quit": "Quit",
        "translator_unreachable": "cannot reach the translation server ({0})",
        "translator_model_missing": "translation model '{0}' is not installed",
        "translator_auth": "the translation server refused the API key",
        "config_invalid": "the settings file is invalid ({0})",
    },
    "tr": {
        "loading": "Modeller yükleniyor…",
        "ready": "Hazır · {0}",
        "problem": "Sorun: {0}",
        "stopped": "Sunucu durdu — günlüğe bakın",
        "autostart": "Windows açılınca başlat",
        "settings": "Ayarları aç (yeniden başlatınca geçerli)",
        "cache": "Önbellek klasörünü aç",
        "log": "Günlüğü aç",
        "quit": "Çıkış",
        "translator_unreachable": "çeviri sunucusuna ulaşılamıyor ({0})",
        "translator_model_missing": "'{0}' çeviri modeli kurulu değil",
        "translator_auth": "çeviri sunucusu API anahtarını reddetti",
        "config_invalid": "ayar dosyası hatalı ({0})",
    },
}


def ui_lang() -> str:
    if sys.platform == "win32":
        try:
            import ctypes

            if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x1F:  # LANG_TURKISH
                return "tr"
        except Exception:
            pass
        return "en"
    import locale

    return "tr" if (locale.getlocale()[0] or "").lower().startswith(("tr", "turkish")) else "en"


S = STRINGS[ui_lang()]


def problem_text(p) -> str:
    """A server Problem in the menu's language (its English text if the code is not known here)."""
    return S[p.code].format(p.arg) if p.code in S else str(p)


# ---- start with Windows (this user only) ----
def _pythonw() -> Path:
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return w if w.exists() else exe


def autostart_command() -> str:
    return f'"{_pythonw()}" "{LAUNCHER}"'


def autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            value, _ = winreg.QueryValueEx(k, RUN_NAME)
            return bool(value)
    except OSError:
        return False


def set_autostart(on: bool) -> None:
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except FileNotFoundError:
                pass


# ---- icon ----
def make_icon(color: tuple[int, int, int]):
    from PIL import Image, ImageDraw

    s = 64
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, s - 3, s - 3), radius=14, fill=(32, 31, 29, 255))
    # the on-air lamp: a filled circle with a soft halo
    d.ellipse((14, 14, s - 15, s - 15), fill=color + (70,))
    d.ellipse((20, 20, s - 21, s - 21), fill=color + (255,))
    return img


def port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sk:
        sk.settimeout(0.3)
        return sk.connect_ex((host, port)) == 0


def setup_logging() -> Path:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = LOG_DIR / "strdub.log"
    h = logging.handlers.RotatingFileHandler(path, maxBytes=5 * 2**20, backupCount=2, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(h)
    for name in ("httpx", "faster_whisper", "speechbrain", "TTS"):
        logging.getLogger(name).setLevel(logging.WARNING)
    # pythonw has no stdout/stderr; what libraries print goes to the log too
    if sys.stdout is None or sys.stderr is None:
        f = open(LOG_DIR / "stdout.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stdout or f
        sys.stderr = sys.stderr or f
    return path


def open_path(p: Path, folder: bool = False) -> None:
    if folder:
        p.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(p))  # noqa: S606
    else:
        subprocess.Popen(["xdg-open", str(p)])


def open_settings() -> None:
    if not config.CONFIG_FILE.exists() and config.EXAMPLE_FILE.exists():
        shutil.copyfile(config.EXAMPLE_FILE, config.CONFIG_FILE)
    open_path(config.CONFIG_FILE)


def main() -> None:
    import pystray
    import uvicorn

    log_path = setup_logging()
    if port_in_use(config.HOST, config.PORT):
        log.info("StrDub is already running (%s:%s); not starting a second copy.", config.HOST, config.PORT)
        return

    from . import server

    state = {"text": S["loading"], "color": GREY}
    uv_config = uvicorn.Config(server.app, host=config.HOST, port=config.PORT, log_level="warning", log_config=None)
    srv = uvicorn.Server(uv_config)
    th = threading.Thread(target=srv.run, name="strdub-server", daemon=True)
    th.start()

    icon = pystray.Icon("StrDub", make_icon(GREY), "StrDub — " + S["loading"])

    def refresh_state() -> None:
        while not srv.should_exit:
            eng = server.engine
            if not th.is_alive():
                text, color = S["stopped"], CORAL
            elif eng is None and server.load_error:
                text, color = S["problem"].format(problem_text(server.load_error)), CORAL
            elif eng is None:
                text, color = S["loading"], GREY
            else:
                p = eng.translator.check()
                text, color = ((S["problem"].format(problem_text(p)), CORAL) if p
                               else (S["ready"].format(f"{config.HOST}:{config.PORT}"), AMBER))
            if (text, color) != (state["text"], state["color"]):
                state.update(text=text, color=color)
                icon.icon = make_icon(color)
                icon.title = f"StrDub — {text}"[:127]
                icon.update_menu()
            time.sleep(2 if eng is None else 10)

    def toggle_autostart(_icon, _item) -> None:
        try:
            set_autostart(not autostart_enabled())
        except OSError as e:
            log.warning("Could not change start with Windows: %s", e)
        icon.update_menu()

    def quit_app(_icon, _item) -> None:
        eng = server.engine
        if eng is not None:
            eng.translator.release()  # the translation model leaves the GPU too
        srv.should_exit = True
        icon.stop()

    server.on_shutdown = lambda: quit_app(None, None)

    icon.menu = pystray.Menu(
        pystray.MenuItem(lambda _: state["text"], None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(S["autostart"], toggle_autostart, checked=lambda _: autostart_enabled()),
        pystray.MenuItem(S["settings"], lambda *_: open_settings()),
        pystray.MenuItem(S["cache"], lambda *_: open_path(config.CACHE_DIR, folder=True)),
        pystray.MenuItem(S["log"], lambda *_: open_path(log_path)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(S["quit"], quit_app),
    )
    threading.Thread(target=refresh_state, name="strdub-tray-state", daemon=True).start()
    log.info("StrDub tray app started. %s", config.summary())
    icon.run()
    srv.should_exit = True
    th.join(timeout=10)
    os._exit(0)  # do not wait for the model threads (daemons)


if __name__ == "__main__":
    main()
