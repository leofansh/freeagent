@echo off
REM V1.308 host trigger: check standing orders that are due, run them once, exit.
REM No threads/timers live inside the service; the host owns "when to run".
setlocal
cd /d "%~dp0.."
set "PYTHONIOENCODING=utf-8"
set "PYTHONPATH=src"
if not exist data mkdir data
python -m freeagent.cli.app run-due --verbose >> "data\run_due.log" 2>&1
endlocal
