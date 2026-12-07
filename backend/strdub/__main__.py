"""Start in a console: `uv run python -m strdub`"""

import logging
import os
import sys

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
# The GPU is shared by Whisper, the translation model, XTTS and Demucs: let Whisper (CTranslate2) keep
# at most 128 MB cached instead of 400 MB.
os.environ.setdefault("CT2_CUDA_CACHING_ALLOCATOR_CONFIG", "4,3,12,134217728")

from .gpu import add_cuda_dlls  # noqa: E402

add_cuda_dlls()

import uvicorn  # noqa: E402

from . import config  # noqa: E402


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("faster_whisper").setLevel(logging.WARNING)
    print(f"StrDub server: http://{config.HOST}:{config.PORT}  ({config.summary()})")
    uvicorn.run("strdub.server:app", host=config.HOST, port=config.PORT, log_level="warning")


if __name__ == "__main__":
    main()
