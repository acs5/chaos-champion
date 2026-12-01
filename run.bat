@echo off
rem Starts Chaos Champion, creating the virtual environment on first run.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo First run: setting up Python environment...
    py -3 -m venv .venv || goto :error
    ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt || goto :error
)
start "" ".venv\Scripts\pythonw.exe" app.py
exit /b 0

:error
echo Setup failed. Make sure Python 3.12+ is installed (https://www.python.org/downloads/).
pause
