@echo off
setlocal
pushd "%~dp0.." || exit /b 1
chcp 65001 >nul
set "PYTHON=python.exe"
if exist ".venv-capture\Scripts\python.exe" set "PYTHON=.venv-capture\Scripts\python.exe"
if exist ".venv\Scripts\python.exe" set "PYTHON=.venv\Scripts\python.exe"
echo Starting Star Rail on the secondary display. Waiting for the game window...
"%PYTHON%" -B -m ext_intf launch starrail
if errorlevel 1 (
    popd
    echo Check the state above. No automatic restart will be attempted.
    pause
    exit /b 1
)
popd
exit /b 0
