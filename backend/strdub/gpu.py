"""Makes the CUDA libraries installed from pip (cuBLAS, cuDNN) findable on Windows."""

import os
import site
import sys
from pathlib import Path


def add_cuda_dlls() -> None:
    if sys.platform != "win32":
        return
    for sp in site.getsitepackages():
        base = Path(sp) / "nvidia"
        if not base.is_dir():
            continue
        for bin_dir in base.glob("*/bin"):
            os.add_dll_directory(str(bin_dir))
            os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
