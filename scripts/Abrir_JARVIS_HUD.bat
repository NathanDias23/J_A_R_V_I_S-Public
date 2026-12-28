@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo Iniciando J.A.R.V.I.S. Neural HUD 3D (Janela Nativa + Duas Palmas)...
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" main.py --hud --native --claps
) else (
    python main.py --hud --native --claps
)
pause
