@echo off
REM Clearpour connector - double-click this to set up. It installs what it needs
REM (including Python, if missing) and then runs the setup wizard.
cd /d "%~dp0"
echo Preparing Clearpour connector...
call "%~dp0ensure-python.bat" install "setup.bat"
if errorlevel 1 goto fail
%PY% -m pip install --quiet --disable-pip-version-check pyodbc requests
%PY% setup_wizard.py
exit /b

:fail
pause
exit /b 1
