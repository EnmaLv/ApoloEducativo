#!/usr/bin/env bash
# Abre la ventana de chat del asistente (para escribirle y ver toda la
# conversación). Asígnalo a un atajo de teclado, igual que hablar.sh.

AQUI="$(dirname "$(readlink -f "$0")")"
PID="${XDG_DATA_HOME:-$HOME/.local/share}/turpial/pid"

en_marcha() {
    local pid
    pid="$(cat "$PID" 2>/dev/null)"
    [ -n "$pid" ] && tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q "asistente"
}

"$AQUI/servicio.sh" iniciar
for _ in $(seq 1 60); do en_marcha && break; sleep 0.25; done

if en_marcha; then
    kill -USR2 "$(cat "$PID")"
else
    notify-send "Asistente" "No pudo arrancar. Mira: $AQUI/servicio.sh estado" 2>/dev/null
    exit 1
fi
