@echo off
setlocal
pushd "%~dp0.." || exit /b 1
".venv-capture\Scripts\python.exe" -B -m scripts.daily_sweep --execute --zzz-only
set "rc=%errorlevel%"
if not "%rc%"=="0" pause
popd
exit /b %rc%
