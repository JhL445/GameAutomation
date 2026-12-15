@echo off
setlocal
pushd "%~dp0.." || exit /b 1
set "PYTHON=python.exe"
if exist ".venv\Scripts\python.exe" set "PYTHON=.venv\Scripts\python.exe"
if exist ".venv-capture\Scripts\python.exe" set "PYTHON=.venv-capture\Scripts\python.exe"
"%PYTHON%" -B -m ext_intf capture %*
set "RESULT=%ERRORLEVEL%"
popd
exit /b %RESULT%
