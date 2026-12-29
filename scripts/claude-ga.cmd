@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "GA_HOME=%~dp0.."
set "GA_ACTION=here"
if /i "%~1"=="clear" goto clearGame
if not "%~2"=="" goto usage
if "%~1"=="" goto run
if /i "%~1"=="status" goto status
if /i "%~1"=="--status" goto status
for %%G in (starrail hsr zzz wuwa wuthering genshin nte silverpalace sp) do if /i "%~1"=="%%G" (
  set "GA_ACTION=here %%G"
  goto run
)
for %%A in (all context) do if /i "%~1"=="%%A" (
  set "GA_ACTION=%%A"
  goto run
)
if /i "%~1"=="--help" goto help
if /i "%~1"=="-h" goto help
:clearGame
if not "%~3"=="" goto usage
for %%G in (starrail hsr zzz wuwa wuthering genshin nte silverpalace sp) do if /i "%~2"=="%%G" (
  set "GA_ACTION=clear %%G"
  goto run
)
goto usage
:usage
echo Usage: claude-ga [all / status / context / clear GAME / starrail / zzz / wuwa / genshin / nte / silverpalace / sp] 1>&2
exit /b 2
:help
echo claude-ga          Select and resume the original shared session in this terminal.
echo claude-ga all      Prepare five game tabs and resume opted-in drafts.
echo claude-ga zzz      Select a game tab for debugging. Also starrail, wuwa, genshin, nte.
echo claude-ga sp       Open the Silver Palace replay channel in this terminal.
echo claude-ga clear zzz  Clear one idle game conversation and rebind in its running tab.
echo claude-ga status   Show channel readiness without starting Claude.
echo claude-ga context  Show recent compaction and token counts without calling Claude.
exit /b 0
:status
set "GA_ACTION=status"
:run
if not exist "%GA_HOME%\.venv-capture\Scripts\python.exe" (
  echo Missing GameAutomation environment. Check GA_HOME in "%~f0". 1>&2
  exit /b 1
)
pushd "%GA_HOME%" || exit /b 1
".venv-capture\Scripts\python.exe" -E -s -B -X utf8 -m scripts.claude_channel_host %GA_ACTION%
set "GA_RESULT=%errorlevel%"
popd
exit /b %GA_RESULT%
