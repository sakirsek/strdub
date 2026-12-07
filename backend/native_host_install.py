"""Chrome native messaging registration, so the extension can start StrDub.

Writes a single registry key for this Windows user only
(HKCU\\Software\\Google\\Chrome\\NativeMessagingHosts\\com.strdub.launcher) and the native_host.json
manifest next to this file. The key lets only the StrDub extension run native_host.py.

    uv run python native_host_install.py                 # install (id derived from the extension folder)
    uv run python native_host_install.py <extension id>  # install for the id shown at chrome://extensions
    uv run python native_host_install.py --remove        # remove
"""

import hashlib
import json
import sys
import winreg
from pathlib import Path

NAME = "com.strdub.launcher"
KEY = rf"Software\Google\Chrome\NativeMessagingHosts\{NAME}"
HERE = Path(__file__).resolve().parent
EXTENSION_DIR = HERE.parent / "extension"
MANIFEST = HERE / "native_host.json"


def unpacked_extension_id(path: Path) -> str:
    """Chrome derives an unpacked extension's id from its folder path (drive letter in upper case)."""
    p = str(path.resolve())
    p = p[0].upper() + p[1:]
    h = hashlib.sha256(p.encode("utf-16-le")).hexdigest()[:32]
    return "".join(chr(ord("a") + int(c, 16)) for c in h)


def install(ext_id: str) -> None:
    MANIFEST.write_text(json.dumps({
        "name": NAME,
        "description": "StrDub launcher: lets the extension start the local server",
        "path": str(HERE / "native_host.cmd"),
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{ext_id}/"],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, KEY) as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, str(MANIFEST))
    print(f"Installed: HKCU\\{KEY}\n  manifest: {MANIFEST}\n  extension: {ext_id}")


def remove() -> None:
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, KEY)
        print(f"Removed: HKCU\\{KEY}")
    except FileNotFoundError:
        print("Not registered.")
    MANIFEST.unlink(missing_ok=True)


if __name__ == "__main__":
    if "--remove" in sys.argv:
        remove()
    else:
        ids = [a for a in sys.argv[1:] if len(a) == 32 and a.isalpha()]
        install(ids[0] if ids else unpacked_extension_id(EXTENSION_DIR))
