@echo off
REM Stops the hidden (windowless) Clearpour MAX feed started at logon.
cd /d "%~dp0"
if exist maxfeed.pid (
  set /p MPID=<maxfeed.pid
  taskkill /PID %MPID% /F >nul 2>&1
  del maxfeed.pid >nul 2>&1
  echo Clearpour MAX feed stopped.
) else (
  echo No running MAX feed found ^(no maxfeed.pid^).
)
echo.
pause
