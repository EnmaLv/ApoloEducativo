#!/usr/bin/env bash
# Mantiene al asistente escuchando en segundo plano, sin terminal.
#
#   servicio.sh iniciar     lo arranca si no está en marcha (para el inicio de sesión)
#   servicio.sh detener     lo cierra
#   servicio.sh reiniciar   detener + iniciar (tras cambiar el código o el .env)
#   servicio.sh estado      dice si está en marcha y muestra lo último del registro
#
# Lo que el asistente escribiría en la terminal queda en servicio.log.

PROYECTO="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
DATOS="${XDG_DATA_HOME:-$HOME/.local/share}/turpial"
PID="$DATOS/pid"
LOG="$DATOS/servicio.log"
PYTHON="$PROYECTO/.venv/bin/python"
[ -x "$PYTHON" ] || PYTHON="$(command -v python3)"

en_marcha() {
    local pid
    pid="$(cat "$PID" 2>/dev/null)"
    [ -n "$pid" ] && tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q "asistente"
}

# El asistente pertenece al escritorio en el que arrancó. Si cerraste sesión y
# entraste en otro (de Hyprland a Plasma, por ejemplo), el que quedó de antes
# ya no tiene pantalla donde dibujar la burbuja: hay que cambiarlo por uno nuevo.
variable_del_proceso() {   # variable_del_proceso NOMBRE
    tr '\0' '\n' < "/proc/$(cat "$PID")/environ" 2>/dev/null | grep -m1 "^$1=" | cut -d= -f2-
}
misma_sesion() {
    [ "$(variable_del_proceso WAYLAND_DISPLAY)" = "$WAYLAND_DISPLAY" ] &&
    [ "$(variable_del_proceso XDG_CURRENT_DESKTOP)" = "$XDG_CURRENT_DESKTOP" ] &&
    [ "$(variable_del_proceso XDG_SESSION_ID)" = "$XDG_SESSION_ID" ]
}

detener() {
    en_marcha || return 0
    kill "$(cat "$PID")"
    for _ in $(seq 1 20); do en_marcha || return 0; sleep 0.2; done
    kill -9 "$(cat "$PID")" 2>/dev/null
}

case "${1:-estado}" in
    iniciar)
        if en_marcha; then
            misma_sesion && exit 0
            echo "--- era de otra sesión de escritorio: lo reinicio ---" >> "$LOG"
            detener
        fi
        mkdir -p "$DATOS"
        [ -f "$LOG" ] && tail -n 400 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"   # el registro no crece sin límite
        echo "--- inicio $(date '+%F %T') en ${XDG_CURRENT_DESKTOP:-?} ---" >> "$LOG"
        cd "$PROYECTO" || exit 1
        setsid -f "$PYTHON" -m asistente --servicio >> "$LOG" 2>&1 < /dev/null
        ;;
    detener)
        detener
        ;;
    reiniciar)
        detener
        "$0" iniciar
        ;;
    estado)
        if en_marcha; then
            echo "En marcha (proceso $(cat "$PID"), escritorio $(variable_del_proceso XDG_CURRENT_DESKTOP))"
            misma_sesion || echo "AVISO: arrancó en otra sesión de escritorio. Ejecuta: $0 reiniciar"
        else
            echo "Detenido"
        fi
        echo "Registro: $LOG"
        tail -n 14 "$LOG" 2>/dev/null
        ;;
    *)
        echo "Uso: $0 iniciar | detener | reiniciar | estado"; exit 2
        ;;
esac
