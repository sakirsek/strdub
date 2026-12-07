@echo off
rem First-time setup: Python environment, settings, models, and the launcher the extension uses.
rem Safe to run again: whatever is already in place is skipped.
chcp 65001 >nul
title StrDub setup
cd /d "%~dp0backend"
where uv >nul 2>nul || (echo uv not found. Install it: https://docs.astral.sh/uv/ & pause & exit /b 1)
echo [1/4] Python environment (PyTorch with CUDA included: a few GB the first time)
uv sync || (pause & exit /b 1)
if not exist config.toml (
  copy config.example.toml config.toml >nul
  echo [2/4] Settings: set target_lang and the models in the file that opens, save it and close Notepad.
  notepad config.toml
) else (
  echo [2/4] Settings: config.toml already exists.
)
echo [3/4] Models
uv run python -m strdub.download || (pause & exit /b 1)
echo [4/4] Launcher for the extension (one registry key for this user)
uv run python native_host_install.py || (pause & exit /b 1)
echo.
echo Done. In Chrome, open chrome://extensions, turn on Developer mode, choose "Load unpacked"
echo and pick the "extension" folder. Then start StrDub.cmd, or just play a video.
pause
