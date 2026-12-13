@echo off
REM Keep the Feishu bridge alive (V1.318).
REM
REM Why a loop and not one shot: the task-runner restart policies need admin
REM rights on this machine, and the Startup folder has none. A plain Windows
REM logon entry can only start the bridge once, so the retry lives here.
REM
REM Stop it: create a file named stop.flag next to this script, then kill the
REM bridge process. The loop checks the flag between restarts.
REM
REM NOTE: keep this file pure ASCII. cmd.exe mis-reads UTF-8 batch files.
setlocal
cd /d "%~dp0.."

:loop
if exist "%~dp0stop.flag" goto done
call "%~dp0_svc_bridge.cmd"
REM The bridge exited (crash, network failure, secret revoked ...). Wait a bit
REM before retrying: a tight loop would fill bridge.log with the same error.
timeout /t 15 /nobreak >nul
goto loop

:done
echo stop.flag found - bridge loop stopped.
endlocal