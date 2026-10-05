#!/usr/bin/env bash
# Hace que el asistente arranque solo al iniciar sesión en escritorios que
# respetan el autoarranque estándar (KDE Plasma, GNOME, XFCE...).
# En Hyprland no hace falta: ahí se usa la línea exec-once de hyprland.conf.
#
#   autoarranque.sh          lo activa
#   autoarranque.sh quitar   lo desactiva

AQUI="$(dirname "$(readlink -f "$0")")"
DESTINO="${XDG_CONFIG_HOME:-$HOME/.config}/autostart/asistente-linux.desktop"

if [ "$1" = "quitar" ]; then
    rm -f "$DESTINO" && echo "Autoarranque desactivado."
    exit 0
fi

mkdir -p "$(dirname "$DESTINO")"
cat > "$DESTINO" <<FIN
[Desktop Entry]
Type=Application
Name=Asistente de voz
Comment=Deja al asistente escuchando el atajo de teclado
Exec="$AQUI/servicio.sh" iniciar
X-GNOME-Autostart-enabled=true
NoDisplay=true
FIN
echo "Listo: arrancará al iniciar sesión. Archivo: $DESTINO"
