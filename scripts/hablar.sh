#!/usr/bin/env bash
# Le da la palabra al asistente desde cualquier ventana: asigna este script a
# un atajo de teclado. Si el asistente no está en marcha (o quedó de otra
# sesión de escritorio), lo arranca primero.

AQUI="$(dirname "$(readlink -f "$0")")"
PID="${XDG_DATA_HOME:-$HOME/.local/share}/turpial/pid"

en_marcha() {
    local pid
    pid="$(cat "$PID" 2>/dev/null)"
    [ -n "$pid" ] && tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q "asistente"
}

"$AQUI/servicio.sh" iniciar                                         # no hace nada si ya está bien arrancado
for _ in $(seq 1 60); do en_marcha && break; sleep 0.25; done       # hasta 15 s: el primer arranque tarda

if en_marcha; then
    kill -USR1 "$(cat "$PID")"
else
    notify-send "Asistente" "No pudo arrancar. Mira: $AQUI/servicio.sh estado" 2>/dev/null
    exit 1
fi
