#!/usr/bin/env bash
# Lanzador rápido de Apolo en Linux (equivalente a scripts/apolo.bat).
set -euo pipefail

PROYECTO="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
PYTHON="$PROYECTO/.venv/bin/python"
[ -x "$PYTHON" ] || PYTHON="$(command -v python3)"

cd "$PROYECTO"
ACCION="${1:-live}"

case "$ACCION" in
    live)
        exec "$PYTHON" -m asistente --live
        ;;
    voz)
        exec "$PYTHON" -m asistente --voz
        ;;
    chat)
        exec "$PROYECTO/scripts/chat.sh"
        ;;
    consola)
        exec "$PYTHON" -m asistente
        ;;
    iniciar|detener|reiniciar|estado)
        exec "$PROYECTO/scripts/servicio.sh" "$ACCION"
        ;;
    probar-voz)
        exec "$PYTHON" -m asistente --probar-voz
        ;;
    *)
        echo "Uso: $0 [live|voz|chat|consola|iniciar|detener|reiniciar|estado|probar-voz]" >&2
        exit 2
        ;;
esac
