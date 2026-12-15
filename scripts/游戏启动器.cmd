@echo off
setlocal
pushd "%~dp0.." || exit /b 1
set "PYTHON=pythonw.exe"
if exist ".venv-capture\Scripts\pythonw.exe" set "PYTHON=.venv-capture\Scripts\pythonw.exe"
if exist ".venv\Scripts\pythonw.exe" set "PYTHON=.venv\Scripts\pythonw.exe"
start "GameAutomation" "%PYTHON%" -B -m apps.launcher
popd
