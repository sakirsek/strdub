"""Starts StrDub in the system tray, without a console window (run with pythonw)."""

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.chdir(HERE)
sys.path.insert(0, str(HERE))

from strdub.tray import main  # noqa: E402

main()
