@echo off
REM Clearpour connector - double-click this to set up. It installs what it needs
REM and then runs the setup wizard (asks a few questions, does the rest for you).
cd /d "%~dp0"
echo Preparing Clearpour connector...
python --version >nul 2>&1
if errorlevel 1 (
  echo.
  echo Python is not installed yet.
  echo Please install Python from https://www.python.org/downloads/
  echo IMPORTANT: on the first screen, tick "Add python.exe to PATH".
  echo Then double-click setup.bat again.
  echo.
  pause
  exit /b 1
)
python -m pip install --quiet --disable-pip-version-check pyodbc
python setup_wizard.py
