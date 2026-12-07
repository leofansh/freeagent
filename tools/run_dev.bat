@echo off
REM FreeAgent DEV server: watch src\freeagent\**.py and restart the Web UI
REM whenever a file is saved. Same shape as tools\run_web.bat, one difference:
REM this one is for editing code, run_web.bat is for using the app.
REM
REM NOTE: keep this file pure ASCII. cmd.exe mis-reads UTF-8 batch files,
REM and Chinese comments corrupt the line boundaries (setlocal gets eaten).
REM
REM What it does NOT do: restart the Feishu bridge. The bridge is a separate
REM process (tools\restart_bridge.py owns it). Edits under feishu\ will print
REM a warning here but will not take effect until that process is restarted.
REM
REM Usage: run_dev.bat            -> port 8770, heartbeat on
REM        run_dev.bat --port 8771
REM        run_dev.bat --no-heartbeat
setlocal
cd /d "%~dp0.."
set "PYTHONIOENCODING=utf-8"
set "PYTHONPATH=src"

REM Locate an interpreter before any import -- order: PATH `python`, the
REM `py` launcher, then the standard per-user and Program Files layouts.
set "PYEXE="
set "PYARG="
where python >nul 2>nul
if not errorlevel 1 set "PYEXE=python"
if not defined PYEXE (
    where py >nul 2>nul
    if not errorlevel 1 (
        set "PYEXE=py"
        set "PYARG=-3"
    )
)
if not defined PYEXE for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do call :try_py "%%D\python.exe"
if not defined PYEXE for /d %%D in ("%ProgramFiles%\Python3*") do call :try_py "%%D\python.exe"
if not defined PYEXE goto no_python

REM Reject interpreters older than 3.11 up front: reaching import with an old
REM one produces a syntax error that blames the wrong thing.
"%PYEXE%" %PYARG% -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)"
if errorlevel 1 goto bad_python

echo.
echo   Dev server: edit any .py under src\freeagent and it restarts itself.
echo   UI:      http://127.0.0.1:8770/  (override with --port)
echo   Stop:    Ctrl+C in this window (the child Web process is stopped too)
echo   Note:    restarting kills sessions that are running right now.
echo            --no-heartbeat turns off the /api/health probe.
echo.
"%PYEXE%" %PYARG% "%~dp0dev_server.py" %*
goto end

:try_py
if defined PYEXE goto :eof
if not exist %1 goto :eof
%1 -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)"
if not errorlevel 1 set "PYEXE=%~1"
goto :eof

:no_python
echo.
echo   Steward needs Python 3.11 or newer, but no interpreter was found
echo   on PATH, in the py launcher, or in the standard install folders.
echo   Install Python 3.11+ from https://www.python.org/downloads/ and retry.
echo.
pause
exit /b 1

:bad_python
echo.
echo   The interpreter found is older than Python 3.11, or it is the
echo   Microsoft Store placeholder. Install the real Python 3.11+ and retry.
echo.
pause
exit /b 1

:end
endlocal
