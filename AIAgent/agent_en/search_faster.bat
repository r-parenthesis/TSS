@echo off
rem Search for plans that finish the perfect earlier than the current ones (tss_plan_faster.py), for uploading to Claude Code.
rem Edit the settings below, then double-click this file or run it from the command prompt.
rem Stopping it (close the window or Ctrl+C) is fine: running it again continues from where it stopped.
setlocal
set PYTHONUTF8=1
cd /d "%~dp0"

rem ---- settings ----
set ROM=twinspri.zip
set BIOS=neogeo.zip
rem characters to search for (comma separated; 3 = Yang Yangyang, 12 = Memory Queen, ...)
set CHARS=3
rem records of human play (1P or 2P) used as hints; leave as is if none
set HUMAN_REC=rec\*.tssrec
rem number of parallel jobs (CPU cores - 1)
set JOBS=3
rem stop starting new formations after this many hours (0 = no limit)
set HOURS=0
rem result file (upload this file to Claude Code)
set OUT=faster_result.json
rem ------------------

python tss_plan_faster.py search --rom %ROM% --bios %BIOS% --chars %CHARS% --records %HUMAN_REC% --jobs %JOBS% --hours %HOURS% -o %OUT%
if errorlevel 1 goto :err
echo.
python tss_plan_faster.py show %OUT%
echo.
echo Upload %OUT% to Claude Code and ask it to merge the plans.
goto :end
:err
echo ERROR (see the messages above)
:end
pause
endlocal
