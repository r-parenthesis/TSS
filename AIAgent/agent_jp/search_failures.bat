@echo off
rem Find the formations the agent (2P) failed in test-play records, search plans for them, and add them to the library.
rem Edit the settings below, then double-click this file or run it from the command prompt.
setlocal
set PYTHONUTF8=1
cd /d "%~dp0"

rem ---- settings ----
set ROM=twinspri.zip
set BIOS=neogeo.zip
rem test-play records of the agent (2P)
set AGENT_REC=rec\*.tssrec
rem records of human play (1P or 2P) used as hints; leave as is if none
set HUMAN_REC=rec\*.tssrec
rem number of parallel jobs (CPU cores - 1)
set JOBS=3
rem ------------------

echo [1/3] failures
python tss_plan_tool.py failures %AGENT_REC% -o failures.txt
if errorlevel 1 goto :err
echo.
echo [2/3] search
python tss_plan_tool.py search --rom %ROM% --bios %BIOS% --from failures.txt --records %HUMAN_REC% --mirror --jobs %JOBS% -o found.json
if errorlevel 1 goto :err
echo.
choice /M "[3/3] Add the plans in found.json to the library (a backup is made first)"
if errorlevel 2 goto :end
python tss_plan_tool.py add found.json --rom %ROM% --bios %BIOS% --first
if errorlevel 1 goto :err
goto :end
:err
echo ERROR (see the messages above)
:end
pause
endlocal
