@echo off
cd /d "%~dp0"
if not exist .venv (
  python --version >nul 2>&1
  if errorlevel 1 (
    echo.
    echo Python is not installed yet.
    echo Please install Python from https://www.python.org/downloads/
    echo IMPORTANT: on the first screen, tick "Add python.exe to PATH".
    echo Then double-click run.bat again.
    echo.
    pause
    exit /b 1
  )
  echo First run: creating a Python environment and installing packages...
  python -m venv .venv
  call .venv\Scripts\activate.bat
  python -m pip install --upgrade pip
  python -m pip install -r requirements.txt
) else (
  call .venv\Scripts\activate.bat
)
python server.py
pause
