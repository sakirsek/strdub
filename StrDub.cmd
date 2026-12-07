@echo off
rem Starts StrDub in the system tray (no console window stays open).
rem To watch the log in a console, use start-strdub.cmd instead.
cd /d "%~dp0backend"
if not exist ".venv\Scripts\pythonw.exe" (
  where uv >nul 2>nul || (echo uv not found. Install it: https://docs.astral.sh/uv/ & pause & exit /b 1)
  uv sync || (pause & exit /b 1)
)
start "" ".venv\Scripts\pythonw.exe" "%~dp0backend\strdub_tray.pyw"
