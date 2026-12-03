#!/usr/bin/env bash
# Instalador para Mac e Linux
set -e
cd "$(dirname "$0")"
echo "=== INSTALADOR - CAMERA DE SEGURANCA ==="
if ! command -v python3 >/dev/null; then
  echo "Instale o Python 3 (Mac: https://www.python.org/downloads/ | Linux: sudo apt install python3 python3-venv)"; exit 1
fi
if [ "$(uname)" = "Linux" ] && ! ldconfig -p 2>/dev/null | grep -q libportaudio; then
  echo "Para ter som, instale: sudo apt install libportaudio2"
fi
echo "[1/4] Criando ambiente..."
[ -x .venv/bin/python ] || python3 -m venv .venv
echo "[2/4] Instalando dependencias..."
.venv/bin/python -m pip install --upgrade pip -q
.venv/bin/python -m pip install -r requirements.txt -q
echo "[3/4] Baixando cloudflared (acesso remoto)..."
if [ ! -x ./cloudflared ] && ! command -v cloudflared >/dev/null; then
  SO=$(uname | tr '[:upper:]' '[:lower:]'); ARQ=$(uname -m)
  case "$ARQ" in x86_64) ARQ=amd64;; aarch64|arm64) ARQ=arm64;; armv7l) ARQ=arm;; esac
  URL=https://github.com/cloudflare/cloudflared/releases/latest/download
  if [ "$SO" = "darwin" ]; then
    curl -L --fail -o cf.tgz "$URL/cloudflared-darwin-$ARQ.tgz" && tar xzf cf.tgz && rm cf.tgz || echo "Aviso: falhou (tente: brew install cloudflared)"
  else
    curl -L --fail -o cloudflared "$URL/cloudflared-linux-$ARQ" || echo "Aviso: falhou"
  fi
  [ -f ./cloudflared ] && chmod +x ./cloudflared
fi
echo "[4/4] Configuracao inicial..."
.venv/bin/python app.py --configurar
chmod +x iniciar.sh
echo "Pronto! Para iniciar: ./iniciar.sh"
[ "$(uname)" = "Darwin" ] && echo "No Mac, permita o acesso a Camera e ao Microfone para o Terminal quando pedir."
./iniciar.sh
