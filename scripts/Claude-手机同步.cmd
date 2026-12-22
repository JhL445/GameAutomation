@echo off
setlocal
pushd "%~dp0.." || exit /b 1
".venv-capture\Scripts\python.exe" -B -m scripts.claude_channel_host ensure
set "rc=%errorlevel%"
if not "%rc%"=="0" pause
popd
exit /b %rc%
