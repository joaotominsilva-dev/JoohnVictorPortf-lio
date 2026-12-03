@echo off
chcp 65001 >nul
cd /d "%~dp0"
".venv\Scripts\python.exe" app.py --configurar
echo Feche a janela da camera e abra de novo para aplicar.
pause
