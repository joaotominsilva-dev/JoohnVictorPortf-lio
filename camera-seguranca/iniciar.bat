@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Camera de Seguranca (NAO FECHE ESTA JANELA)
if not exist ".venv\Scripts\python.exe" ( echo Rode o instalar.bat primeiro. & pause & exit /b 1 )
start "" "http://localhost:8080"
:loop
".venv\Scripts\python.exe" app.py
echo O programa parou. Reiniciando em 5 segundos... (feche a janela para encerrar)
timeout /t 5 >nul
goto loop
