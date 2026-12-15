@echo off
setlocal
pushd "%~dp0.." || exit /b 1
chcp 65001 >nul
set "PYTHON=python.exe"
if exist ".venv-capture\Scripts\python.exe" set "PYTHON=.venv-capture\Scripts\python.exe"
if exist ".venv\Scripts\python.exe" set "PYTHON=.venv\Scripts\python.exe"
echo Stopping Star Rail directly...
"%PYTHON%" -B -m ext_intf close starrail
if errorlevel 1 (
    popd
    pause
    exit /b 1
)
popd
exit /b 0
