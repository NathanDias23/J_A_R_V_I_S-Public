@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo Iniciando J.A.R.V.I.S. Ilha Dinamica (Always-on-Top)...
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" main.py --island
) else (
    python main.py --island
)
pause
