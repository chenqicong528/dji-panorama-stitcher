@echo off
chcp 65001 >nul
setlocal
set "PY=C:\WorkBuddyShared\py\venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%~dp0run.py" %*
if errorlevel 1 pause
