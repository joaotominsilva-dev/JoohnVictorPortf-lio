@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Instalador - Camera de Seguranca
echo.
echo ==========================================
echo    INSTALADOR - CAMERA DE SEGURANCA
echo ==========================================
echo.

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY ( where python >nul 2>nul && python --version >nul 2>nul && set "PY=python" )
if not defined PY (
  echo [1/5] Python nao encontrado. Instalando pelo winget...
  winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
  if errorlevel 1 (
    echo.
    echo Nao consegui instalar o Python automaticamente.
    echo Baixe em https://www.python.org/downloads/ e MARQUE a opcao "Add Python to PATH".
    echo Depois rode este instalador de novo.
    pause
    exit /b 1
  )
  echo.
  echo Python instalado. FECHE esta janela e rode o instalar.bat de novo.
  pause
  exit /b 0
)
echo [1/5] Python encontrado.

echo [2/5] Criando ambiente...
if not exist ".venv\Scripts\python.exe" %PY% -m venv .venv
if errorlevel 1 ( echo Erro criando o ambiente. & pause & exit /b 1 )

echo [3/5] Instalando dependencias (pode demorar alguns minutos)...
".venv\Scripts\python.exe" -m pip install --upgrade pip -q
".venv\Scripts\python.exe" -m pip install -r requirements.txt -q
if errorlevel 1 ( echo Erro instalando dependencias. Verifique a internet. & pause & exit /b 1 )

echo [4/5] Baixando o tunel de acesso remoto (cloudflared)...
if not exist "cloudflared.exe" (
  curl -L --fail -o cloudflared.exe https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe
  if errorlevel 1 echo Aviso: nao consegui baixar o cloudflared. O acesso remoto ficara desativado.
)

echo [5/5] Configuracao inicial...
".venv\Scripts\python.exe" app.py --configurar

echo.
set /p AUTO="Iniciar a camera automaticamente quando o Windows ligar? (s/n): "
if /i "%AUTO%"=="s" (
  powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup')+'\Camera de Seguranca.lnk');$s.TargetPath='%~dp0iniciar.bat';$s.WorkingDirectory='%~dp0';$s.WindowStyle=7;$s.Save()"
  echo Inicio automatico ativado.
)
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Camera de Seguranca.lnk');$s.TargetPath='%~dp0iniciar.bat';$s.WorkingDirectory='%~dp0';$s.Save()"

echo.
echo ==========================================
echo  PRONTO! Atalho "Camera de Seguranca" criado na Area de Trabalho.
echo  Iniciando a camera agora...
echo ==========================================
timeout /t 3 >nul
call iniciar.bat
