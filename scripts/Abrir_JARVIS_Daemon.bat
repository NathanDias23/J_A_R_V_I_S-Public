@echo off
chcp 65001 >nul
cd /d "%~dp0.."
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" main.py --daemon --native
) else if exist ".venv\Scripts\python.exe" (
    start "" ".venv\Scripts\python.exe" main.py --daemon --native
) else (
    where pythonw >nul 2>&1
    if %errorlevel%==0 (
        start "" pythonw main.py --daemon --native
    ) else (
        start "" python main.py --daemon --native
    )
)
