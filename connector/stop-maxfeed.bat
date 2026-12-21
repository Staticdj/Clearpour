@echo off
REM Stops the hidden (windowless) Clearpour MAX feed started at logon.
cd /d "%~dp0"
if not exist maxfeed.pid goto nopid
REM Read the PID outside any ( ) block: %MPID% inside a block is expanded
REM before the block runs, so it would still be empty there.
set "MPID="
set /p MPID=<maxfeed.pid
if not defined MPID goto stale
taskkill /PID %MPID% /F >nul 2>&1
if errorlevel 1 goto stale
del maxfeed.pid >nul 2>&1
echo Clearpour MAX feed stopped.
goto end

:stale
del maxfeed.pid >nul 2>&1
echo The MAX feed was not running ^(maxfeed.pid was out of date^).
echo If one is still running, end pythonw.exe / ClearpourSetup.exe in Task Manager.
goto end

:nopid
echo No running MAX feed found ^(no maxfeed.pid^).

:end
echo.
pause
