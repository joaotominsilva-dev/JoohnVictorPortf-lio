#!/usr/bin/env bash
cd "$(dirname "$0")"
while true; do
  .venv/bin/python app.py
  echo "O programa parou. Reiniciando em 5s... (Ctrl+C para encerrar)"
  sleep 5
done
