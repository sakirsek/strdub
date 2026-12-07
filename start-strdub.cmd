@echo off
rem Starts the StrDub server in this console, with its log.
chcp 65001 >nul
title StrDub server
cd /d "%~dp0backend"
where uv >nul 2>nul || (echo uv not found. Install it: https://docs.astral.sh/uv/ & pause & exit /b 1)
uv run python -m strdub
pause
