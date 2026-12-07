@echo off
rem Chrome native messaging: the StrDub extension starts the server through this file (native_host.py).
"%~dp0.venv\Scripts\python.exe" -I "%~dp0native_host.py" %*
