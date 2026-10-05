#!/usr/bin/env bash
# Deja el asistente listo en una PC nueva. Ejecutar dentro de la carpeta del proyecto:
#
#     ./instalar.sh
#
# Hace cuatro cosas y se puede repetir sin romper nada:
#   1. Instala los paquetes del sistema (audio, reproductor, burbuja).
#   2. Crea el entorno de Python (.venv) e instala las librerías.
#   3. Crea el archivo .env si no existe (las claves las pones tú).
#   4. Da permisos a los scripts.
# Lo que NO hace, porque depende de cada escritorio: asignar el atajo de teclado
# y el arranque automático. Al terminar te dice cómo.

set -e
cd "$(dirname "$(readlink -f "$0")")"
AQUI="$(pwd)"
SUDO="sudo"; [ "$(id -u)" = "0" ] && SUDO=""
paso() { printf '\n\033[1m%s\033[0m\n' "$1"; }

paso "1/4 Paquetes del sistema"
if command -v pacman >/dev/null; then            # Arch, CachyOS, Manjaro, EndeavourOS
    $SUDO pacman -S --needed --noconfirm python git xdg-utils portaudio mpv libnotify \
        python-gobject python-cairo gtk3 gtk-layer-shell
elif command -v apt-get >/dev/null; then         # Debian, Ubuntu, Mint, Canaima
    $SUDO apt-get update
    $SUDO apt-get install -y python3 python3-venv git xdg-utils libportaudio2 mpv libnotify-bin \
        python3-gi python3-gi-cairo gir1.2-gtk-3.0
    $SUDO apt-get install -y gir1.2-gtklayershell-0.1 ||
        echo "AVISO: no hay gtk-layer-shell en esta distribución; la burbuja saldrá como ventana normal."
elif command -v dnf >/dev/null; then             # Fedora (mpv puede requerir el repositorio RPM Fusion)
    $SUDO dnf install -y python3 git xdg-utils portaudio mpv libnotify python3-gobject gtk3 gtk-layer-shell ||
        echo "AVISO: algún paquete no se instaló; revisa la lista de arriba."
else
    echo "No reconozco el gestor de paquetes. Instala a mano: Python 3.10+, PortAudio, mpv, libnotify,"
    echo "PyGObject, GTK 3 y gtk-layer-shell. Luego vuelve a ejecutar este script."
fi

paso "2/4 Entorno de Python"
PYTHON="$(command -v python3 || command -v python)"
"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' ||
    { echo "Hace falta Python 3.10 o superior (este es $("$PYTHON" -V))."; exit 1; }
[ -x .venv/bin/python ] || "$PYTHON" -m venv .venv
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements.txt
echo "Librerías instaladas en $AQUI/.venv"

paso "3/4 Archivo de claves"
if [ -f .env ]; then
    echo "Ya existe .env; no lo toco."
else
    cp .env.example .env
    chmod 600 .env
    echo "Creado .env a partir de la plantilla. Falta poner tus claves."
fi

paso "4/4 Permisos y comprobación"
chmod +x scripts/*.sh instalar.sh
.venv/bin/python -m unittest discover -s tests 2>&1 | tail -n 1

cat <<FIN

Instalado. Lo que queda por hacer a mano:

  1. Claves:      edita $AQUI/.env  (basta GEMINI_API_KEY para empezar)
  2. Probar:      .venv/bin/python -m asistente --probar-voz
  3. Atajo de teclado -> $AQUI/scripts/hablar.sh
       Hyprland:  bind = SUPER, A, exec, $AQUI/scripts/hablar.sh
       Plasma:    Preferencias del sistema > Atajos > Añadir nuevo > Orden
  4. Arranque automático:
       Hyprland:  exec-once = $AQUI/scripts/servicio.sh iniciar
       Plasma y otros:  scripts/autoarranque.sh
FIN
