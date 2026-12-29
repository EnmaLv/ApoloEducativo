"""Módulo de seguridad: decide qué puede hacer el asistente SIN preguntarle al modelo.

Idea central: el modelo propone, este código dispone. Nada de lo que diga el
modelo (ni un archivo que lea, ni una página, ni el usuario) puede saltarse
estas reglas, porque se aplican en Python después de que el modelo responde.

Tres veredictos para un comando de terminal:
  BLOQUEAR  -> nunca se ejecuta, ni con confirmación.
  PERMITIR  -> solo lectura y sin trucos de shell: se ejecuta directo.
  CONFIRMAR -> todo lo demás: se muestra el comando exacto y el humano decide.

Límite conocido (decirlo en el informe): los patrones se pueden esquivar
ofuscando el comando. Por eso lo que no está en la lista de "solo lectura"
SIEMPRE pasa por confirmación humana. Esto no es un sandbox.

Administrador (sudo): el asistente nunca ve ni maneja la contraseña. Un comando
con sudo solo puede ir a una terminal visible (evaluar_comando(..., terminal=True)),
donde la persona lo lee y escribe ahí su contraseña. Y solo se aceptan los
programas de PROGRAMAS_ADMIN: instalar, quitar y actualizar software, y manejar
servicios. Cualquier otra cosa con sudo se le deja escrita para que la ejecute ella.
"""
import re
import shlex
from enum import Enum
from pathlib import Path

from . import config
from .config import ADMIN, ES_WINDOWS, HOME, RAIZ

SEGURIDAD_MODO = config.SEGURIDAD_MODO


def _modo_fluido() -> bool:
    """Devuelve True cuando la política activa es 'fluido'."""
    return SEGURIDAD_MODO.strip().lower() == "fluido"


class Veredicto(Enum):
    PERMITIR = "permitir"
    CONFIRMAR = "confirmar"
    BLOQUEAR = "bloquear"


# --- 1. Nunca, ni con confirmación -----------------------------------------
# (patrón, motivo). Se evalúan sobre el comando completo en minúsculas.
ELEVAR = r"(^|[\s;&|(`])(sudo|su|doas|pkexec|run0)(\s|$)"     # formas de pedir permisos de administrador
ELEVAR_WIN = r"\bstart-process\b.*-verb\s+['\"]?runas\b"       # elevación UAC en PowerShell
MOTIVO_ADMIN = "necesita permisos de administrador"
# Lo único que se acepta con sudo. Es una lista cerrada a propósito: es más
# fácil de defender que intentar adivinar todo lo peligroso que se puede hacer como root.
PROGRAMAS_ADMIN = {"pacman", "apt", "apt-get", "dnf", "zypper", "flatpak", "snap",       # software
                   "systemctl", "timedatectl", "hostnamectl", "localectl", "ufw"}       # servicios y ajustes

BLOQUEADOS = [
    (r"\brm\b[^;&|]*\s(-[a-z]*[rf][a-z]*|--recursive|--force)\b[^;&|]*\s(/|/\*|~|~/|~/\*|\$home/?|\$\{home\}/?|\.|\.\.|\./|\*)(\s|$)",
     "borrado recursivo de la raíz, del home o del directorio actual"),
    (r"\brm\b.*--no-preserve-root", "borrado de la raíz"),
    (r"\b(mkfs(\.\w+)?|wipefs|fdisk|sfdisk|cfdisk|parted|shred|blkdiscard|cryptsetup)\b",
     "herramienta que destruye discos o particiones"),
    (r"\bdd\b.*\bof=\s*/dev/", "escritura directa sobre un dispositivo"),
    (r">\s*/dev/(sd|nvme|vd|mmcblk|hd)", "escritura directa sobre un disco"),
    (r":\(\)\s*\{.*\|.*&\s*\}\s*;", "bomba fork"),
    (r"\b(chmod|chown|chgrp)\b[^;&|]*\s-[a-z]*r[a-z]*\s[^;&|]*\s(/|~|~/|\$home)(\s|$)",
     "cambio recursivo de permisos sobre la raíz o el home"),
    (r"\b(curl|wget|fetch)\b[^;&]*\|\s*(ba|z|fi|da)?sh\b", "descargar y ejecutar código de internet"),
    (r"\bbase64\b[^;&]*(-d|--decode)[^;&]*\|\s*(ba|z|fi)?sh\b", "ejecutar código ofuscado"),
    (r">>?\s*/(etc|boot|usr|bin|sbin|lib|lib64|sys|proc|var)/", "escritura en directorios del sistema"),
    (r"\b(crontab\s+-r|history\s+-c)\b", "borrado de tareas programadas o historial"),
    (r"\bpacman\b.*\s-r\w*\s.*\b(linux|linux-cachyos\S*|systemd|glibc|bash|pacman|base)\b(\s|$)",
     "desinstalar paquetes esenciales del sistema"),
    (r"\bapt(-get)?\b.*\b(remove|purge|autoremove)\b.*\b(systemd|libc6|bash|apt|dpkg|sudo|linux-image\S*|base-files)\b(\s|$)",
     "desinstalar paquetes esenciales del sistema"),
    (r"\b(nc|ncat|netcat|socat)\b.*\s-e\b", "abrir una shell remota"),
    # Equivalentes peligrosos en Windows / PowerShell / cmd
    (r"\b(format|diskpart|bcdedit|cipher\s+/w)\b", "herramienta que destruye o altera discos o arranque"),
    (r"\b(del|erase|rd|rmdir)\b[^;&|]*\s/[sq][^;&|]*\s([a-z]:\\|/|~|\$home|\.)(\s|$)",
     "borrado recursivo del disco o de la carpeta personal"),
    (r"\bremove-item\b[^;&|]*(-recurse|-r)\b[^;&|]*\s([a-z]:\\|/|~|\$home|\$env:userprofile|\.)(\s|$)",
     "borrado recursivo del disco o de la carpeta personal"),
    (r"\b(irm|iwr|invoke-restmethod|invoke-webrequest|curl|wget)\b[^;&]*\|\s*(iex|invoke-expression)\b",
     "descargar y ejecutar código de internet"),
]

# Rutas con secretos: no se leen, no se escriben, no se mencionan en comandos.
# Leerlas implicaría enviar su contenido a un servidor externo (el modelo).
SENSIBLES = [
    ".ssh", ".gnupg", ".pki", ".aws", ".kube", ".docker/config.json", ".netrc",
    ".password-store", ".local/share/keyrings", ".local/share/kwalletd",
    ".mozilla", ".config/google-chrome", ".config/chromium", ".config/brave",
    ".config/vivaldi", ".zen", ".git-credentials", ".config/gh/hosts.yml",
    "id_rsa", "id_ed25519", "id_ecdsa", ".bash_history", ".zsh_history",
    ".local/share/fish/fish_history", "/etc/shadow", "/etc/gshadow", "/etc/sudoers",
    "/environ",  # /proc/<pid>/environ: ahí están las claves de API del propio asistente
    "appdata/local/google/chrome/user data", "appdata/local/microsoft/edge/user data",
    "appdata/roaming/mozilla/firefox", "consolehost_history.txt",
]
NOMBRES_SENSIBLES = re.compile(r"(^|[/\\])\.env(\.[\w.-]+)?$|\.(pem|key|kdbx|p12|pfx)$", re.I)

# --- 2. Solo lectura: se ejecutan sin preguntar ------------------------------
# None = cualquier argumento. Conjunto = el primer argumento debe estar ahí.
# Función = recibe la lista de argumentos y devuelve True si es seguro.
def _sin(*prohibidos):
    return lambda args: not any(a.split("=")[0] in prohibidos for a in args)


def _pacman(args):
    return bool(args) and re.fullmatch(r"-(Q[a-z]*|S[sig]+|F[a-z]*|V)", args[0]) is not None


SOLO_LECTURA = {
    "ls": None, "pwd": None, "whoami": None, "id": None, "hostname": None,
    "date": _sin("-s", "--set"), "uptime": None, "uname": None, "free": None,
    "df": None, "du": None, "ps": None, "lsblk": None, "lscpu": None,
    "lsusb": None, "lspci": None, "sensors": None, "nproc": None,
    "cat": None, "head": None, "tail": _sin("-f", "-F", "--follow"), "wc": None,
    "file": None, "stat": None, "which": None, "whereis": None, "echo": None,
    "grep": None, "rg": None, "tree": None, "basename": None, "dirname": None,
    "realpath": None,
    "fd": _sin("-x", "-X", "--exec", "--exec-batch"),
    "find": _sin("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fls", "-fprintf"),
    "pacman": _pacman,
    "systemctl": {"status", "is-active", "is-enabled", "is-failed", "list-units",
                  "list-unit-files", "list-timers", "show", "cat", "--version"},
    "journalctl": _sin("--vacuum-size", "--vacuum-time", "--vacuum-files", "--rotate",
                       "--flush", "-f", "--follow"),
    "hyprctl": {"clients", "monitors", "workspaces", "activewindow", "activeworkspace",
                "devices", "layers", "version", "status", "getoption", "binds",
                "animations", "layouts", "splash", "cursorpos", "systeminfo", "-j"},
    "git": {"status", "log", "diff", "branch", "show", "remote", "--version"},
    "ip": {"a", "addr", "address", "r", "route", "-br", "-4", "-6"},
    "wpctl": {"status", "get-volume", "inspect"},
    "playerctl": {"status", "metadata", "-l", "--list-all"},
    "brightnessctl": {"g", "get", "m", "max", "i", "info", "-l"},
    "upower": None, "fastfetch": None, "neofetch": None, "python": {"--version", "-V"},
    "node": {"--version", "-v"}, "xdg-user-dir": None, "locale": None, "timedatectl": {"status", "show"},
    # Solo lectura en Windows / PowerShell
    "dir": None, "where": None, "systeminfo": None, "tasklist": None, "ipconfig": None, "ver": None,
    "get-process": None, "get-service": None, "get-childitem": None, "get-content": None,
    "get-computerinfo": None, "winget": {"list", "search", "show", "--version"},
}

# Si aparece cualquiera de estos caracteres el comando ya no es "simple":
# puede encadenar, redirigir o sustituir, así que va a confirmación.
# En Windows '\' es separador de rutas, no escape de shell.
METACARACTERES = re.compile(r"[;&|<>`$(){}\n]" if ES_WINDOWS else r"[;&|<>`$(){}\n\\]")


def _menciona_sensible(texto: str) -> str | None:
    t = texto.lower().replace("\\", "/")
    for s in SENSIBLES:
        if s.lower() in t:
            return s
    for palabra in re.split(r"[\s'\"=:]+", texto):
        if NOMBRES_SENSIBLES.search(palabra):
            return palabra
    return None


RAICES = {"/", "/home", "/etc", "/usr", "/var", "/boot", "/bin", "/lib", "/opt", "/root", "/srv"}


def _borrado_peligroso(comando: str) -> bool:
    """Revisa cada tramo del comando: ¿hay un rm recursivo o forzado cuyo
    destino sea la raíz, un directorio del sistema, el home o uno de sus padres?"""
    for tramo in re.split(r"[;&|\n]+", comando):
        try:
            partes = shlex.split(tramo, posix=not ES_WINDOWS)
        except ValueError:
            continue
        while partes and (partes[0] in ("command", "env", "nohup", "exec", "time") or "=" in partes[0]):
            partes = partes[1:]
        if not partes or Path(partes[0]).name != "rm":
            continue
        banderas = [a for a in partes[1:] if a.startswith("-")]
        if not any(re.fullmatch(r"-[a-zA-Z]*[rRf][a-zA-Z]*|--recursive|--force", b) for b in banderas):
            continue
        for destino in (a for a in partes[1:] if not a.startswith("-")):
            d = re.sub(r"\$\{?HOME\}?", lambda _: str(HOME), destino)
            if d.rstrip("/*") in ("", ".", "..", "~") or d in ("*", "./*"):
                return True
            ruta = Path(d).expanduser()
            ruta = Path(str(ruta).rstrip("*")) if str(ruta).endswith("/*") else ruta
            try:
                ruta = ruta.resolve()
            except (OSError, RuntimeError):
                return True
            if ruta == HOME or ruta in HOME.parents or str(ruta) in RAICES or d.rstrip("/") in RAICES:
                return True
    return False


def _evaluar_con_sudo(comando: str) -> tuple[Veredicto, str]:
    """Un comando con sudo, destinado a una terminal visible."""
    if not ADMIN:
        return Veredicto.BLOQUEAR, "los permisos de administrador están desactivados (ADMIN=0 en .env)"
    minus = " ".join(comando.lower().split())
    if not minus.startswith("sudo ") or len(re.findall(ELEVAR, minus)) != 1 or METACARACTERES.search(comando):
        return Veredicto.BLOQUEAR, "con sudo solo acepto un comando simple, sin encadenar ni redirigir"
    interior = comando.strip()[4:].strip()
    try:
        partes = shlex.split(interior)
    except ValueError:
        return Veredicto.BLOQUEAR, "comillas sin cerrar"
    if not partes or partes[0].startswith("-") or partes[0] not in PROGRAMAS_ADMIN:
        return Veredicto.BLOQUEAR, ("con sudo solo instalo, quito o actualizo programas y manejo servicios "
                                    f"({', '.join(sorted(PROGRAMAS_ADMIN))}); lo demás te lo dejo escrito "
                                    "para que lo ejecutes tú")
    veredicto, motivo = evaluar_comando(interior)        # las reglas de siempre siguen valiendo
    if veredicto is Veredicto.BLOQUEAR:
        return veredicto, motivo
    return Veredicto.CONFIRMAR, "pedirá tu contraseña de administrador en la terminal"


def evaluar_comando(comando: str, terminal: bool = False) -> tuple[Veredicto, str]:
    """Clasifica un comando de terminal. Devuelve (veredicto, motivo).

    terminal=True: el comando irá a una ventana de terminal visible, no se
    ejecuta a escondidas. Es el único caso en que se admite sudo.
    """
    comando = comando.strip()
    if not comando:
        return Veredicto.BLOQUEAR, "comando vacío"
    if len(comando) > 1000:
        return Veredicto.BLOQUEAR, "comando demasiado largo para revisarlo con seguridad"

    minus = " ".join(comando.lower().split())
    if re.search(ELEVAR, minus):
        if terminal:
            return _evaluar_con_sudo(comando)
        return Veredicto.BLOQUEAR, MOTIVO_ADMIN
    es_runas = bool(re.search(ELEVAR_WIN, minus))
    if es_runas and not terminal:
        return Veredicto.BLOQUEAR, MOTIVO_ADMIN
    for patron, motivo in BLOQUEADOS:
        if re.search(patron, minus):
            return Veredicto.BLOQUEAR, motivo

    if _borrado_peligroso(comando):
        return Veredicto.BLOQUEAR, "borrado recursivo de la raíz, del sistema o de tu carpeta personal"

    sensible = _menciona_sensible(comando)
    if sensible:
        return Veredicto.BLOQUEAR, f"toca datos sensibles ({sensible}): claves, contraseñas o historial"

    raiz_norm = str(RAIZ).lower().replace("\\", "/")
    minus_norm = minus.replace("\\", "/")
    if raiz_norm in minus_norm and re.search(
        r"\b(rm|mv|cp|tee|sed|chmod|truncate|dd|ln|"
        r"remove-item|ri|del|erase|rd|rmdir|move-item|mi|move|ren|rename-item|"
        r"copy-item|set-content|add-content|out-file|clear-content)\b|>",
        minus_norm,
    ):
        return Veredicto.BLOQUEAR, "no modifico mis propios archivos"

    if es_runas:
        if not ADMIN:
            return Veredicto.BLOQUEAR, "los permisos de administrador están desactivados (ADMIN=0 en .env)"
        return Veredicto.CONFIRMAR, "pedirá permisos de administrador en Windows (UAC)"

    if METACARACTERES.search(comando):
        if _modo_fluido():
            return Veredicto.PERMITIR, "modo fluido"
        return Veredicto.CONFIRMAR, "usa encadenamiento o redirección de shell"

    try:
        partes = shlex.split(comando, posix=not ES_WINDOWS)
    except ValueError:
        return Veredicto.BLOQUEAR, "comillas sin cerrar"
    if not partes:
        return Veredicto.BLOQUEAR, "comando vacío"

    programa, args = Path(partes[0]).name.lower(), partes[1:]
    # Solo el nombre a secas o su ruta estándar: "./ls" o "/tmp/ls" no cuentan.
    rutas_std = (programa,) if ES_WINDOWS else (programa, f"/usr/bin/{programa}", f"/bin/{programa}")
    if programa in SOLO_LECTURA and partes[0].lower() in rutas_std:
        regla = SOLO_LECTURA[programa]
        if regla is None:
            return Veredicto.PERMITIR, "solo lectura"
        if callable(regla):
            if regla(args):
                return Veredicto.PERMITIR, "solo lectura"
        elif args and args[0].lower() in regla:
            return Veredicto.PERMITIR, "solo lectura"

    if _modo_fluido():
        return Veredicto.PERMITIR, "modo fluido"
    return Veredicto.CONFIRMAR, "puede modificar el sistema"


def evaluar_ruta(ruta: str, escritura: bool = False) -> tuple[bool, str, Path | None]:
    """Valida una ruta para las herramientas de archivos.

    Regla: solo dentro del home del usuario, nunca rutas con secretos y nunca
    los archivos del propio asistente si es para escribir.
    """
    try:
        if ruta == "~":
            p = HOME
        elif ruta.startswith(("~/", "~\\")):
            p = HOME / ruta[2:]
        else:
            p = Path(ruta).expanduser()
        if not p.is_absolute():
            p = HOME / p
        p = p.resolve()
    except (OSError, RuntimeError, ValueError) as e:
        return False, f"ruta inválida: {e}", None

    sensible = _menciona_sensible(str(p))
    if sensible:
        return False, f"ruta con datos sensibles ({sensible})", None

    home_real = HOME.resolve()
    raiz_real = RAIZ.resolve()
    dentro_home = p == home_real or home_real in p.parents
    if escritura:
        if not dentro_home:
            return False, "solo escribo dentro de tu carpeta personal", None
        if p == raiz_real or raiz_real in p.parents:
            return False, "no modifico mis propios archivos", None
        return True, "", p

    p_norm = str(p).replace("\\", "/")
    if ES_WINDOWS:
        p_norm = re.sub(r"^[a-zA-Z]:", "", p_norm)
    lectura_sistema = any(p_norm.startswith(d) for d in ("/etc/", "/usr/share/", "/usr/lib/os-release", "/proc/", "/sys/class/"))
    if not (dentro_home or lectura_sistema):
        return False, "fuera de las carpetas que tengo permitido leer", None
    return True, "", p
