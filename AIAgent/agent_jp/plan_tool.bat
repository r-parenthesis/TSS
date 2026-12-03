@echo off
rem Twinkle Star Sprites plan tool (tss_plan_tool.py). Usage: plan_tool.bat <command> [options]
rem   plan_tool.bat failures rec\*.tssrec -o failures.txt
rem   plan_tool.bat search --rom twinspri.zip --bios neogeo.zip --from failures.txt --records rec\*.tssrec --jobs 3
rem   plan_tool.bat add found.json --rom twinspri.zip --bios neogeo.zip --first
rem   plan_tool.bat status
setlocal
set PYTHONUTF8=1
python "%~dp0tss_plan_tool.py" %*
endlocal
