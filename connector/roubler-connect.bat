@echo off
REM Double-click to connect Clearpour to Roubler (one-time).
REM You need the client ID and client secret Roubler gave you. It gives you a
REM Roubler login link, you approve access, and it saves roubler_token.json here.
cd /d "%~dp0"
call "%~dp0ensure-python.bat" install "roubler-connect.bat"
if errorlevel 1 goto fail
%PY% -c "import requests" >nul 2>&1
if not errorlevel 1 goto run
echo Installing the 'requests' package...
%PY% -m pip install --quiet --disable-pip-version-check requests
if errorlevel 1 goto pipfail
:run
%PY% roubler_connect.py
echo.
pause
exit /b

:pipfail
echo.
echo Could not install the 'requests' package. Check this PC is online, then
echo double-click roubler-connect.bat again.
:fail
pause
exit /b 1
