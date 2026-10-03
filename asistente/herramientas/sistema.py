"""Herramientas generales del sistema: terminal, información y abrir aplicaciones."""
import os
import platform
import shlex
import shutil
import signal
import subprocess
from pathlib import Path

from ..config import HOME, TIEMPO_COMANDO, entorno_limpio
from ..registro import registrar
from ..seguridad import Veredicto, evaluar_comando, evaluar_ruta
from . import herramienta


def correr(argv_o_texto, shell: bool = False, tiempo: int = TIEMPO_COMANDO) -> tuple[int, str]:
    """Ejecuta un proceso con límite de tiempo y sin las claves de API en su entorno.
    Si se pasa del tiempo se mata el grupo entero (el comando y sus hijos)."""
    try:
        p = subprocess.Popen(
            argv_o_texto, shell=shell, cwd=HOME, env=entorno_limpio(), text=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            start_new_session=True, executable="/bin/bash" if shell else None,
        )
    except (OSError, ValueError) as e:
        return 127, f"no se pudo ejecutar: {e}"
    try:
        salida, _ = p.communicate(timeout=tiempo)
        return p.returncode, salida or ""
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.communicate()
        return 124, f"cancelado: superó {tiempo} s"


@herramienta(
    "ejecutar_comando",
    "Ejecuta un comando de terminal (bash) y devuelve su salida. Úsala solo si ninguna "
    "otra herramienta sirve. Los comandos de solo lectura corren directo; los demás piden "
    "confirmación al usuario. No hay sudo: si hace falta, explica el comando para que el "
    "usuario lo ejecute.",
    {"comando": {"type": "string", "description": "Comando exacto, una sola línea."}},
    ["comando"],
)
def ejecutar_comando(ctx, comando: str) -> str:
    veredicto, motivo = evaluar_comando(comando)
    registrar("comando", comando=comando, veredicto=veredicto.value, motivo=motivo)
    if veredicto is Veredicto.BLOQUEAR:
        return f"BLOQUEADO por seguridad: {motivo}. No lo reintentes con otra forma; explícaselo al usuario."
    if veredicto is Veredicto.CONFIRMAR:
        if not ctx.confirmar(f"Ejecutar en la terminal ({motivo}):\n\n    {comando}\n"):
            registrar("comando_rechazado", comando=comando)
            return "El usuario NO autorizó el comando. No insistas; pregunta qué prefiere."
    codigo, salida = correr(comando, shell=True)
    return f"[código de salida {codigo}]\n{salida.strip() or '(sin salida)'}"


@herramienta(
    "info_sistema",
    "Datos reales del equipo: distribución, kernel, escritorio, CPU, memoria, disco y tiempo encendido.",
)
def info_sistema(ctx) -> str:
    datos = {}
    try:
        for linea in Path("/etc/os-release").read_text().splitlines():
            if linea.startswith("PRETTY_NAME="):
                datos["Distribución"] = linea.split("=", 1)[1].strip('"')
    except OSError:
        pass
    datos["Kernel"] = platform.release()
    datos["Escritorio"] = os.getenv("XDG_CURRENT_DESKTOP", "desconocido")
    datos["Sesión"] = os.getenv("XDG_SESSION_TYPE", "desconocida")
    try:
        mem = dict(l.split(":", 1) for l in Path("/proc/meminfo").read_text().splitlines())
        total = int(mem["MemTotal"].split()[0]) / 1048576
        libre = int(mem["MemAvailable"].split()[0]) / 1048576
        datos["Memoria"] = f"{total - libre:.1f} GB usados de {total:.1f} GB"
        for linea in Path("/proc/cpuinfo").read_text().splitlines():
            if linea.startswith("model name"):
                datos["CPU"] = linea.split(":", 1)[1].strip()
                break
        seg = float(Path("/proc/uptime").read_text().split()[0])
        datos["Encendido"] = f"{int(seg // 3600)} h {int(seg % 3600 // 60)} min"
    except (OSError, KeyError, ValueError):
        pass
    d = shutil.disk_usage(HOME)
    datos["Disco (home)"] = f"{d.used / 1e9:.0f} GB usados de {d.total / 1e9:.0f} GB"
    return "\n".join(f"{k}: {v}" for k, v in datos.items())


def _aplicaciones() -> list[dict]:
    """Lee los lanzadores .desktop: solo se pueden abrir programas que el
    sistema ya ofrece en su menú, no binarios arbitrarios."""
    apps, vistos = [], set()
    dirs = [HOME / ".local/share/applications", Path("/usr/share/applications"),
            Path("/var/lib/flatpak/exports/share/applications"),
            HOME / ".local/share/flatpak/exports/share/applications"]
    for d in dirs:
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.desktop")):
            if f.name in vistos:
                continue
            vistos.add(f.name)
            campos, en_seccion = {}, False
            try:
                for linea in f.read_text(errors="ignore").splitlines():
                    if linea.startswith("["):
                        en_seccion = linea.strip() == "[Desktop Entry]"
                    elif en_seccion and "=" in linea:
                        k, v = linea.split("=", 1)
                        campos.setdefault(k.strip(), v.strip())
            except OSError:
                continue
            if campos.get("Type") == "Application" and campos.get("Exec") \
                    and campos.get("NoDisplay") != "true" and campos.get("Terminal") != "true":
                apps.append({"id": f.stem, "nombre": campos.get("Name", f.stem),
                             "nombre_es": campos.get("Name[es]", ""),
                             "generico": campos.get("GenericName[es]", campos.get("GenericName", "")),
                             "exec": campos["Exec"]})
    return apps


@herramienta(
    "abrir_aplicacion",
    "Abre un programa gráfico instalado (por ejemplo firefox, dolphin, kitty). "
    "Si no hay coincidencia devuelve nombres parecidos.",
    {"nombre": {"type": "string", "description": "Nombre del programa."}},
    ["nombre"],
)
def abrir_aplicacion(ctx, nombre: str) -> str:
    busca = nombre.lower().strip()
    apps = _aplicaciones()

    def puntos(a):
        campos = [a["id"].lower(), a["nombre"].lower(), a["nombre_es"].lower()]
        if busca in campos or busca == Path(a["exec"].split()[0]).name.lower():
            return 3
        if any(busca in c for c in campos):
            return 2
        return 1 if busca in a["generico"].lower() else 0

    candidatas = sorted((a for a in apps if puntos(a)), key=puntos, reverse=True)
    if not candidatas:
        return f"No encontré ninguna aplicación instalada que coincida con «{nombre}»."
    mejor = candidatas[0]
    if len(candidatas) > 1 and puntos(mejor) == puntos(candidatas[1]) < 3:
        return "Hay varias coincidencias, pregunta cuál: " + ", ".join(a["nombre"] for a in candidatas[:6])
    try:
        argv = [a for a in shlex.split(mejor["exec"]) if not (a.startswith("%") and len(a) == 2)]
        subprocess.Popen(argv, cwd=HOME, env=entorno_limpio(), start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, ValueError) as e:
        return f"No se pudo abrir {mejor['nombre']}: {e}"
    registrar("abrir_aplicacion", app=mejor["id"])
    return f"Abierto: {mejor['nombre']}"


# Gestores de archivos conocidos, por orden de preferencia cuando hay varios.
GESTORES = ["dolphin", "nautilus", "thunar", "nemo", "pcmanfm-qt", "pcmanfm", "caja", "cosmic-files"]


def gestor_archivos() -> str | None:
    """Programa con el que mostrar una carpeta.

    No basta con xdg-open: en muchos escritorios sin configurar, el programa
    "predeterminado" para carpetas acaba siendo una terminal (kitty se registra
    para ese tipo) y la carpeta se abre como una consola. Orden:
      1. GESTOR_ARCHIVOS en .env, si se quiere forzar uno.
      2. El predeterminado del sistema, solo si de verdad es un gestor de archivos.
      3. El primero de la lista que esté instalado.
    """
    elegido = os.getenv("GESTOR_ARCHIVOS", "").strip()
    if elegido and shutil.which(elegido):
        return elegido
    try:
        consulta = subprocess.run(["xdg-mime", "query", "default", "inode/directory"], capture_output=True,
                                  text=True, timeout=3, env=entorno_limpio())
        predeterminado = consulta.stdout.strip().lower()
    except (OSError, subprocess.SubprocessError):
        predeterminado = ""
    for gestor in GESTORES:
        if gestor in predeterminado and shutil.which(gestor):
            return gestor
    return next((g for g in GESTORES if shutil.which(g)), None)


@herramienta(
    "abrir",
    "Abre una carpeta en el gestor de archivos, un archivo con su programa predeterminado, "
    "o una dirección web en el navegador.",
    {"destino": {"type": "string", "description": "Ruta dentro del home o URL http(s)."}},
    ["destino"],
)
def abrir(ctx, destino: str) -> str:
    if destino.startswith(("http://", "https://")):
        if any(c in destino for c in " \n\"'`"):
            return "URL inválida."
        objetivo = destino
    else:
        ok, motivo, ruta = evaluar_ruta(destino)
        if not ok:
            return f"BLOQUEADO: {motivo}"
        if not ruta.exists():
            return f"No existe: {ruta}"
        objetivo = str(ruta)
        gestor = gestor_archivos() if ruta.is_dir() else None
        if gestor:
            subprocess.Popen([gestor, objetivo], cwd=HOME, env=entorno_limpio(), start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            registrar("abrir", destino=objetivo, con=gestor)
            return f"Carpeta abierta en el gestor de archivos ({gestor}): {objetivo}"
    if not shutil.which("xdg-open"):
        return "Falta xdg-open (paquete xdg-utils)."
    subprocess.Popen(["xdg-open", objetivo], cwd=HOME, env=entorno_limpio(), start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    registrar("abrir", destino=objetivo)
    return f"Abierto: {objetivo}"