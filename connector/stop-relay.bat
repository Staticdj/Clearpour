@echo off
REM Stops the hidden (windowless) Clearpour relay started at logon.
cd /d "%~dp0"
if exist relay.pid (
  set /p RPID=<relay.pid
  taskkill /PID %RPID% /F >nul 2>&1
  del relay.pid >nul 2>&1
  echo Clearpour relay stopped.
) else (
  echo No running relay found ^(no relay.pid^).
  echo If one is still running, end pythonw.exe / ClearpourSetup.exe in Task Manager.
)
echo.
pause
