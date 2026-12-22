@echo off
REM Clearpour live relay - keep this running so managers can see live data
REM (Brief / Overview / Flags / Ask) on their phones. It serves requests from
REM the cloud dashboard against this PC's Idealpos database. Read-only.
cd /d "%~dp0"
call "%~dp0ensure-python.bat"
if errorlevel 1 goto nopython
REM Brief and Ask need 'requests'; PCs set up before setup.bat installed it lack it.
%PY% -c "import requests" >nul 2>&1
if not errorlevel 1 goto run
echo Installing the 'requests' package...
echo %date% %time% Installing missing 'requests' package.>> relay.log
%PY% -m pip install --quiet --disable-pip-version-check requests >> relay.log 2>&1
if errorlevel 1 echo %date% %time% Could not install 'requests' - Brief and Ask will not work until this PC is online and serve.bat is restarted.>> relay.log
:run
%PY% relay.py >> relay.log 2>&1
exit /b

:nopython
echo %date% %time% Python is not installed - relay not started. Run setup.bat to install it.>> relay.log
echo.
echo Python is not installed yet.
echo Double-click setup.bat to install it, then double-click serve.bat again.
echo.
pause
exit /b 1
