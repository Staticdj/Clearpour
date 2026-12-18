@echo off
REM Stops the hidden (windowless) Clearpour relay started at logon.
cd /d "%~dp0"
if not exist relay.pid goto nopid
REM Read the PID outside any ( ) block: %RPID% inside a block is expanded
REM before the block runs, so it would still be empty there.
set "RPID="
set /p RPID=<relay.pid
if not defined RPID goto stale
taskkill /PID %RPID% /F >nul 2>&1
if errorlevel 1 goto stale
del relay.pid >nul 2>&1
echo Clearpour relay stopped.
goto end

:stale
del relay.pid >nul 2>&1
echo The relay was not running ^(relay.pid was out of date^).
echo If one is still running, end pythonw.exe / ClearpourSetup.exe in Task Manager.
goto end

:nopid
echo No running relay found ^(no relay.pid^).
echo If one is still running, end pythonw.exe / ClearpourSetup.exe in Task Manager.

:end
echo.
pause
