@echo off
cd /d "%~dp0"
if not exist .venv (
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
