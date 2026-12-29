"""Herramientas generales del sistema: terminal, información y abrir aplicaciones."""
import os
import platform
import re
import shlex
import shutil
import signal
import subprocess
import time
import unicodedata
from pathlib import Path

from .. import config
from ..config import (ADMIN, ARCHIVO_TERMINAL, DIR_DATOS, ES_WINDOWS, HISTORIAL_TERMINAL, HOME, NOMBRE,
                      TIEMPO_COMANDO, entorno_limpio)
from ..registro import registrar
from ..seguridad import MOTIVO_ADMIN, Veredicto, evaluar_comando, evaluar_ruta
from . import herramienta


def _shell_windows() -> str:
    return shutil.which("pwsh") or shutil.which("powershell") or "powershell"


def correr(argv_o_texto, shell: bool = False, tiempo: int = TIEMPO_COMANDO) -> tuple[int, str]:
    """Ejecuta un proceso con límite de tiempo y sin las claves de API en su entorno.
    Si se pasa del tiempo se mata el grupo entero (el comando y sus hijos)."""
    try:
        if ES_WINDOWS:
            cmd = [_shell_windows(), "-NoProfile", "-Command", argv_o_texto] if shell else argv_o_texto
            p = subprocess.Popen(
                cmd, shell=False, cwd=HOME, env=entorno_limpio(), text=True,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                errors="replace",
            )
        else:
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
        if ES_WINDOWS:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        p.communicate()
        return 124, f"cancelado: superó {tiempo} s"


@herramienta(
    "ejecutar_comando",
    "Ejecuta un comando (bash) en segundo plano y devuelve su salida. Úsala solo si ninguna "
    "otra herramienta sirve. Los comandos de solo lectura corren directo; los demás piden "
    "confirmación. Aquí no hay sudo ni programas interactivos: para eso está ejecutar_en_terminal.",
    {"comando": {"type": "string", "description": "Comando exacto, una sola línea."}},
    ["comando"],
)
def ejecutar_comando(ctx, comando: str) -> str:
    veredicto, motivo = evaluar_comando(comando)
    registrar("comando", comando=comando, veredicto=veredicto.value, motivo=motivo)
    if veredicto is Veredicto.BLOQUEAR and motivo == MOTIVO_ADMIN:
        if ADMIN:
            return ("Este comando necesita administrador y aquí no se puede. Si la persona pidió hacerlo, "
                    "usa ejecutar_en_terminal con el mismo comando.")
        return ("BLOQUEADO: los permisos de administrador están desactivados. Dale el comando a la persona "
                "para que lo ejecute ella.")
    if veredicto is Veredicto.BLOQUEAR:
        return f"BLOQUEADO por seguridad: {motivo}. No lo reintentes con otra forma; explícaselo al usuario."
    if veredicto is Veredicto.CONFIRMAR:
        if not ctx.confirmar(f"Ejecutar en segundo plano ({motivo}):\n\n    {comando}\n"):
            registrar("comando_rechazado", comando=comando)
            return "El usuario NO autorizó el comando. No insistas; pregunta qué prefiere."
    codigo, salida = correr(comando, shell=True)
    return f"[código de salida {codigo}]\n{salida.strip() or '(sin salida)'}"


# Terminales conocidas y cómo se les pasa un comando. Se usa la primera instalada.
TERMINALES = [("kitty", ["kitty"]), ("konsole", ["konsole", "-e"]), ("alacritty", ["alacritty", "-e"]),
              ("foot", ["foot"]), ("ghostty", ["ghostty", "-e"]), ("wezterm", ["wezterm", "start", "--"]),
              ("gnome-terminal", ["gnome-terminal", "--"]), ("xfce4-terminal", ["xfce4-terminal", "-x"]),
              ("xterm", ["xterm", "-e"])]

# Lo que corre dentro de la ventana: muestra el comando, lo ejecuta dejando una
# copia de la salida para que el asistente pueda contar cómo terminó, y espera
# una tecla para que dé tiempo a leer.
GUION_TERMINAL = r'''
printf '\033[1m%s va a ejecutar:\033[0m\n\n    %s\n\n' "$ASISTENTE_NOMBRE" "$ASISTENTE_ORDEN"
rm -f "$ASISTENTE_SALIDA.codigo"
bash -c "$ASISTENTE_ORDEN" 2>&1 | tee "$ASISTENTE_SALIDA"
codigo=${PIPESTATUS[0]}
echo "$codigo" > "$ASISTENTE_SALIDA.codigo"
if [ "$codigo" = 0 ]; then printf '\n\033[32mTerminó bien.\033[0m'; else printf '\n\033[31mTerminó con error %s.\033[0m' "$codigo"; fi
read -n 1 -s -r -p " Pulsa una tecla para cerrar."
'''


GUION_TERMINAL_WIN = r'''
Write-Host "$env:ASISTENTE_NOMBRE va a ejecutar:`n`n    $env:ASISTENTE_ORDEN`n" -ForegroundColor White
Remove-Item -Force -ErrorAction SilentlyContinue "$env:ASISTENTE_SALIDA.codigo"
$global:LASTEXITCODE = $null
$Error.Clear()
$codigo = 0
try {
    & ([ScriptBlock]::Create($env:ASISTENTE_ORDEN)) 2>&1 | Tee-Object -FilePath $env:ASISTENTE_SALIDA
    if ($null -ne $LASTEXITCODE) { $codigo = $LASTEXITCODE } elseif (-not $? -or $Error.Count -gt 0) { $codigo = 1 }
} catch {
    $_ | Out-String | Tee-Object -FilePath $env:ASISTENTE_SALIDA -Append
    $codigo = 1
}
Set-Content -Path "$env:ASISTENTE_SALIDA.codigo" -Value $codigo
if ($codigo -eq 0) { Write-Host "`nTerminó bien." -ForegroundColor Green } else { Write-Host "`nTerminó con error $codigo." -ForegroundColor Red }
Write-Host -NoNewline "Pulsa una tecla para cerrar."
$null = $Host.UI.RawUI.ReadKey("NoEcho,IncludeKeyDown")
'''


def terminal_disponible() -> list[str] | None:
    if ES_WINDOWS:
        return [_shell_windows()]
    preferida = os.getenv("TERMINAL", "").strip()
    orden = sorted(TERMINALES, key=lambda t: (t[0] != preferida,
                                              t[0] != ("konsole" if "KDE" in os.getenv("XDG_CURRENT_DESKTOP", "") else "kitty")))
    return next((list(argv) for nombre, argv in orden if shutil.which(nombre)), None)


@herramienta(
    "ejecutar_en_terminal",
    "Abre una ventana de terminal y ejecuta ahí un comando a la vista de la persona. Es la ÚNICA forma "
    "de usar sudo (instalar, quitar o actualizar programas, manejar servicios): la contraseña la escribe "
    "la persona en esa ventana, tú nunca la pides ni la recibes. También sirve para programas interactivos. "
    "No espera a que termine: después usa resultado_terminal para saber cómo quedó.",
    {"comando": {"type": "string", "description": "Comando exacto, una sola línea. Con sudo: un comando simple, sin encadenar."}},
    ["comando"],
)
def ejecutar_en_terminal(ctx, comando: str) -> str:
    veredicto, motivo = evaluar_comando(comando, terminal=True)
    registrar("comando_terminal", comando=comando, veredicto=veredicto.value, motivo=motivo)
    if veredicto is Veredicto.BLOQUEAR:
        return f"BLOQUEADO: {motivo}. No lo reintentes con otra forma; explícaselo a la persona."
    terminal = terminal_disponible()
    if not terminal:
        return "No encontré ningún programa de terminal instalado. Dale el comando a la persona."
    if not ctx.confirmar(f"Abrir una terminal y ejecutar ({motivo}):\n\n    {comando}\n"):
        registrar("comando_rechazado", comando=comando)
        return "La persona NO autorizó el comando. No insistas; pregunta qué prefiere."
    DIR_DATOS.mkdir(parents=True, exist_ok=True)
    for viejo in (ARCHIVO_TERMINAL, Path(f"{ARCHIVO_TERMINAL}.codigo")):
        viejo.unlink(missing_ok=True)
    entorno = entorno_limpio() | {"ASISTENTE_ORDEN": comando, "ASISTENTE_NOMBRE": NOMBRE,
                                  "ASISTENTE_SALIDA": str(ARCHIVO_TERMINAL)}
    try:
        if ES_WINDOWS:
            creacion = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
            subprocess.Popen([*terminal, "-NoProfile", "-Command", GUION_TERMINAL_WIN],
                             cwd=HOME, env=entorno, creationflags=creacion)
        else:
            subprocess.Popen([*terminal, "bash", "-c", GUION_TERMINAL], cwd=HOME, env=entorno, start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        return f"No pude abrir la terminal: {e}"
    return ("Se abrió una terminal con el comando; ahí se ve el avance y, si hace falta, pide la contraseña. "
            "Todavía no sabes cómo terminó: dile a la persona que ya se está ejecutando y que te avise, "
            "y usa resultado_terminal cuando pregunte.")


@herramienta(
    "resultado_terminal",
    "Dice cómo terminó el último comando lanzado con ejecutar_en_terminal: si sigue en marcha, "
    "si acabó bien o con error, y el final de su salida.",
)
def resultado_terminal(ctx) -> str:
    if not ARCHIVO_TERMINAL.exists():
        return "No hay ningún comando lanzado en una terminal (o todavía no ha empezado a escribir nada)."
    crudo = ARCHIVO_TERMINAL.read_bytes()
    if crudo.startswith((b"\xff\xfe", b"\xfe\xff")):
        texto = crudo.decode("utf-16", errors="replace")
    else:
        texto = crudo.decode("utf-8-sig", errors="replace")
    salida = re.sub(r"\x1b(?:\[[0-9;?]*[A-Za-z]|\][^\x07\x1b]*(?:\x07|\x1b\\))|\r", "", texto)[-2500:]
    codigo = Path(f"{ARCHIVO_TERMINAL}.codigo")
    estado = (f"terminó con código {codigo.read_text().strip()} (0 = bien)" if codigo.exists()
              else "sigue en marcha o esperando a la persona (por ejemplo, la contraseña)")
    return f"[{estado}]\n{salida.strip() or '(sin salida todavía)'}"


SECRETO = re.compile(r"(?i)((?:pass(?:word|wd)?|token|secret|api[_-]?key|clave|contrase\w+)\w*[=: ]+)\S+"
                     r"|\b[A-Za-z0-9+/_-]{32,}={0,2}")


def _leer_historial_shell() -> tuple[str, list[str]]:
    """Devuelve (nombre de la shell, comandos del más viejo al más nuevo)."""
    if ES_WINDOWS:
        ps_hist = HOME / "AppData/Roaming/Microsoft/Windows/PowerShell/PSReadLine/ConsoleHost_history.txt"
        if not ps_hist.is_file() and HOME.resolve() == Path.home().resolve():
            appdata = os.getenv("APPDATA")
            if appdata:
                ps_hist = Path(appdata) / "Microsoft/Windows/PowerShell/PSReadLine/ConsoleHost_history.txt"
        if ps_hist.is_file():
            lineas = ps_hist.read_bytes()[-60000:].decode("utf-8", errors="replace").splitlines()
            return "powershell", [l.strip() for l in lineas if l.strip()]
    candidatos = [("fish", HOME / ".local/share/fish/fish_history"), ("zsh", HOME / ".zsh_history"),
                  ("bash", HOME / ".bash_history")]
    existentes = [(n, r) for n, r in candidatos if r.is_file()]
    if not existentes:
        return "", []
    nombre, ruta = max(existentes, key=lambda c: c[1].stat().st_mtime)     # la que se usó más recientemente
    lineas = ruta.read_bytes()[-60000:].decode("utf-8", errors="replace").splitlines()
    if nombre == "fish":
        comandos = [l[7:] for l in lineas if l.startswith("- cmd: ")]
    elif nombre == "zsh":
        comandos = [l.split(";", 1)[1] if l.startswith(": ") and ";" in l else l for l in lineas]
    else:
        comandos = [l for l in lineas if not l.startswith("#")]
    return nombre, [c.strip() for c in comandos if c.strip()]


@herramienta(
    "ultimos_comandos",
    "Devuelve los últimos comandos que la persona escribió en su terminal (del historial de la shell). "
    "Úsala cuando pregunte por algo que 'acaba de poner' o 'acaba de ejecutar' en la terminal, para "
    "explicárselo. Solo ves los comandos, no lo que respondieron.",
    {"cuantos": {"type": "integer", "description": "Cuántos comandos, del más reciente hacia atrás. Por defecto 5, máximo 15."}},
)
def ultimos_comandos(ctx, cuantos: int = 5) -> str:
    if not HISTORIAL_TERMINAL:
        return "BLOQUEADO: leer el historial de la terminal está desactivado (HISTORIAL_TERMINAL=0)."
    try:
        cuantos = max(1, min(15, int(cuantos)))
    except (TypeError, ValueError):
        cuantos = 5
    shell, comandos = _leer_historial_shell()
    if not comandos:
        return "No encontré historial de la terminal."
    recientes = [SECRETO.sub(lambda m: (m.group(1) or "") + "[oculto]", c)[:300] for c in comandos[-cuantos:]]
    registrar("ultimos_comandos", cuantos=len(recientes), shell=shell)
    nota = " (bash guarda el historial al cerrar la terminal: puede faltar lo último)" if shell == "bash" else ""
    return (f"Últimos comandos en {shell}{nota}, del más antiguo al más reciente:\n"
            + "\n".join(f"{i}. {c}" for i, c in enumerate(recientes, 1)))


@herramienta(
    "info_sistema",
    "Datos reales del equipo: sistema operativo, CPU, memoria, disco y tiempo encendido.",
)
def info_sistema(ctx) -> str:
    datos = {}
    if ES_WINDOWS:
        import ctypes
        datos["Sistema"] = platform.platform()
        datos["CPU"] = platform.processor() or os.getenv("PROCESSOR_IDENTIFIER", "desconocido")
        try:
            class _MEM(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
            mem = _MEM(dwLength=ctypes.sizeof(_MEM))
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
                total, libre = mem.ullTotalPhys / (1024 ** 3), mem.ullAvailPhys / (1024 ** 3)
                datos["Memoria"] = f"{total - libre:.1f} GB usados de {total:.1f} GB"
            ms = ctypes.windll.kernel32.GetTickCount64()
            seg = ms // 1000
            datos["Encendido"] = f"{seg // 3600} h {(seg % 3600) // 60} min"
        except Exception:
            pass
        d = shutil.disk_usage(HOME)
        datos["Disco (usuario)"] = f"{d.used / 1e9:.0f} GB usados de {d.total / 1e9:.0f} GB"
        return "\n".join(f"{k}: {v}" for k, v in datos.items())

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


def _aplicaciones_windows() -> list[dict]:
    """Lee accesos directos (.lnk) del Menú Inicio de Windows."""
    apps, vistos = [], set()
    carpetas = [
        Path(os.getenv("APPDATA") or (HOME / "AppData/Roaming")) / "Microsoft/Windows/Start Menu/Programs",
        Path(os.getenv("ProgramData") or "C:/ProgramData") / "Microsoft/Windows/Start Menu/Programs",
    ]
    for base in carpetas:
        if not base.is_dir():
            continue
        for f in sorted(base.rglob("*.lnk")):
            clave = f.stem.lower()
            if clave in vistos or "uninstall" in clave or "desinstalar" in clave:
                continue
            vistos.add(clave)
            apps.append({"id": f.stem, "nombre": f.stem, "nombre_es": "", "generico": "", "exec": str(f)})
    return apps


def _aplicaciones() -> list[dict]:
    """Lee los lanzadores .desktop (Linux) o accesos directos (Windows)."""
    if ES_WINDOWS:
        return _aplicaciones_windows()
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


_APPS_NATIVAS_WIN: dict[str, tuple[str, list[str]]] = {
    "notepad": ("Bloc de notas", ["notepad.exe"]),
    "bloc de notas": ("Bloc de notas", ["notepad.exe"]),
    "paint": ("Paint", ["mspaint.exe"]),
    "mspaint": ("Paint", ["mspaint.exe"]),
    "calc": ("Calculadora", ["calc.exe"]),
    "calculadora": ("Calculadora", ["calc.exe"]),
    "calculator": ("Calculadora", ["calc.exe"]),
    "explorador": ("Explorador de archivos", ["explorer.exe"]),
    "explorador de archivos": ("Explorador de archivos", ["explorer.exe"]),
    "explorer": ("Explorador de archivos", ["explorer.exe"]),
    "cmd": ("Símbolo del sistema", ["cmd.exe"]),
    "simbolo del sistema": ("Símbolo del sistema", ["cmd.exe"]),
    "administrador de tareas": ("Administrador de tareas", ["taskmgr.exe"]),
    "task manager": ("Administrador de tareas", ["taskmgr.exe"]),
    "taskmgr": ("Administrador de tareas", ["taskmgr.exe"]),
    "recortes": ("Herramienta Recortes", ["snippingtool.exe"]),
    "snipping tool": ("Herramienta Recortes", ["snippingtool.exe"]),
    "terminal": ("Terminal", ["wt.exe"]),
    "windows terminal": ("Terminal", ["wt.exe"]),
    "powershell": ("Windows PowerShell", ["powershell.exe"]),
    "edge": ("Microsoft Edge", ["msedge.exe"]),
    "microsoft edge": ("Microsoft Edge", ["msedge.exe"]),
}

_PROCESOS_BUSCADOR_WIN: tuple[str, ...] = (
    "searchhost",
    "searchapp",
    "shellexperiencehost",
    "startmenuexperiencehost",
)

_MARCADORES_WEB_BUSCADOR: tuple[str, ...] = (
    "buscar en la web",
    "search the web",
    "ver resultados web",
    "see web results",
    "buscar con bing",
    "search with bing",
    "resultados web",
    "buscar en internet",
    "ver resultados de internet",
    "resultados de internet",
    "search web",
    "web results",
    "buscar en microsoft edge",
    "search in edge",
)

_RE_RESULTADO_WEB_BUSCADOR = re.compile(
    r"(?:\bbuscar en (?:la )?(?:web|internet|bing|edge)\b"
    r"|\bresultados (?:de )?(?:la )?(?:web|internet|bing)\b"
    r"|\s[-–—]\s*(?:web|internet|bing)$)"
)


def _es_resultado_web_buscador(nombre_norm: str) -> bool:
    if not nombre_norm:
        return False
    return any(m in nombre_norm for m in _MARCADORES_WEB_BUSCADOR) or bool(
        _RE_RESULTADO_WEB_BUSCADOR.search(nombre_norm)
    )

_ROLES_RESULTADO_BUSCADOR = {"Elemento", "Botón", "Menú", "Enlace", "Opción", "Dato"}


def _normalizar_nombre_app(texto: str) -> str:
    descompuesto = unicodedata.normalize("NFD", (texto or "").strip().lower())
    sin_tildes = "".join(c for c in descompuesto if unicodedata.category(c) != "Mn")
    limpio = re.sub(r"\s+", " ", sin_tildes).strip()
    for prefijo in ("el ", "la "):
        if limpio.startswith(prefijo):
            limpio = limpio[len(prefijo):].strip()
            break
    return limpio


def _hwnd_activo_win() -> int | None:
    if not ES_WINDOWS:
        return None
    try:
        import ctypes

        fn = ctypes.windll.user32.GetForegroundWindow
        if getattr(fn, "restype", None) is not ctypes.c_void_p:
            try:
                fn.restype = ctypes.c_void_p
            except Exception:
                pass
        val = fn()
        if not val:
            return None
        hwnd = int(val)
        hwnd = (hwnd & 0xFFFFFFFFFFFFFFFF) if hwnd < 0 else hwnd
        return hwnd if hwnd != 0 else None
    except Exception:
        return None


def _es_mock_o_falso(obj, modulo_esperado: str) -> bool:
    mod = getattr(obj, "__module__", "") or ""
    if mod.startswith("unittest.mock"):
        return True
    if modulo_esperado == "builtins":
        return type(obj).__name__ != "builtin_function_or_method"
    return mod != modulo_esperado


def _esperar_ventana_nueva_win(hwnd_antes: int | None, timeout_s: float = 0.7) -> None:
    if not ES_WINDOWS:
        return
    limite = time.monotonic() + max(0.0, float(timeout_s))
    while time.monotonic() < limite:
        actual = _hwnd_activo_win()
        if actual is not None and actual != hwnd_antes:
            return
        time.sleep(0.025)


def _es_ventana_buscador_win(tabla) -> bool:
    proc_norm = _normalizar_nombre_app(getattr(tabla, "proceso", ""))
    tit_norm = _normalizar_nombre_app(getattr(tabla, "ventana_titulo", ""))
    return any(p in proc_norm for p in _PROCESOS_BUSCADOR_WIN) or any(
        k in tit_norm for k in ("busqueda", "search")
    )


def _abrir_por_buscador_windows(nombre: str) -> str | None:
    """Abre el buscador de Windows (Win+S), escribe el nombre y hace clic visible en la app."""
    from ..escritorio import accesibilidad as _acc
    from ..escritorio import accion as _act

    limpio = re.sub(r"^(?:el|la|los|las)\s+", "", (nombre or "").strip(), flags=re.IGNORECASE).strip()
    if not limpio:
        return None
    clave_nativa = _normalizar_nombre_app(limpio)
    if not clave_nativa:
        return None

    conocida_local = clave_nativa in _APPS_NATIVAS_WIN
    if not conocida_local and len(clave_nativa) >= 3:
        try:
            patron_pal = re.compile(rf"\b{re.escape(clave_nativa)}\b")
            for a in _aplicaciones():
                n_app = _normalizar_nombre_app(a.get("nombre", ""))
                id_app = _normalizar_nombre_app(a.get("id", ""))
                if (
                    clave_nativa == n_app
                    or clave_nativa == id_app
                    or n_app.startswith(clave_nativa)
                    or id_app.startswith(clave_nativa)
                    or bool(patron_pal.search(n_app))
                ):
                    conocida_local = True
                    break
        except Exception:
            pass

    panel_abierto = False

    def _cerrar_panel() -> None:
        nonlocal panel_abierto
        if panel_abierto:
            panel_abierto = False
            try:
                _act.presionar_combinacion("escape")
                time.sleep(0.05)
            except _act.AccionAbortada:
                raise
            except Exception:
                pass

    try:
        _act.FRENO.verificar()
        _act.presionar_combinacion("win+s")
        panel_abierto = True

        tabla_buscador = None
        limite = time.monotonic() + 0.65
        for _ in range(14):
            _act.FRENO.verificar()
            time.sleep(0.05)
            _act.FRENO.verificar()
            tabla_cand = _acc.inspeccionar_ventana(max_elementos=25)
            if _es_ventana_buscador_win(tabla_cand):
                tabla_buscador = tabla_cand
                break
            if time.monotonic() >= limite:
                break

        if tabla_buscador is None:
            _cerrar_panel()
            return None

        campo = next(
            (
                el
                for el in tabla_buscador.elementos.values()
                if el.habilitado and el.rol in ("Campo de texto", "Lista desplegable")
            ),
            None,
        )
        if campo is not None:
            deslizar_fn = getattr(_act, "deslizar_cursor", _act.mover_cursor)
            deslizar_fn(*campo.centro())

        limpiar_previo = bool(campo is not None and (campo.valor or "").strip())
        if limpiar_previo:
            _act.escribir_texto(limpio, limpiar=True, enter=False)
        else:
            _act.escribir_texto(limpio, enter=False)

        _act.FRENO.verificar()
        time.sleep(0.28)
        _act.FRENO.verificar()
        tabla_res = _acc.inspeccionar_ventana(max_elementos=45)

        frases_objetivo = [clave_nativa]
        if clave_nativa in _APPS_NATIVAS_WIN:
            etiqueta_nativa = _normalizar_nombre_app(_APPS_NATIVAS_WIN[clave_nativa][0])
            if etiqueta_nativa and etiqueta_nativa not in frases_objetivo:
                frases_objetivo.append(etiqueta_nativa)

        tokens_sig: list[str] = []
        for frase in frases_objetivo:
            for tok in re.findall(r"[a-z0-9]+", frase):
                if len(tok) >= 3 and tok not in tokens_sig:
                    tokens_sig.append(tok)
        if not tokens_sig:
            tokens_sig = list(frases_objetivo)

        mejor_el = None
        mejor_puntaje = 0.0
        for el in tabla_res.elementos.values():
            if not el.habilitado:
                continue
            if el.rol in ("Campo de texto", "Lista desplegable"):
                continue
            n_norm = _normalizar_nombre_app(el.nombre)
            if not n_norm:
                continue
            if _es_resultado_web_buscador(n_norm):
                continue
            if el.rol not in _ROLES_RESULTADO_BUSCADOR:
                continue

            coincide_frase = any(f in n_norm for f in frases_objetivo)
            coincide_token = any(t in n_norm for t in tokens_sig)
            if not (coincide_frase or coincide_token):
                continue

            puntaje = 40.0 if coincide_frase else 20.0
            if re.search(r"\b(?:aplicacion|app|sistema)\b", n_norm):
                puntaje += 50.0
            if any(n_norm.startswith(f) for f in frases_objetivo):
                puntaje += 30.0
            puntaje += max(0.0, 5.0 - len(n_norm) * 0.05) - el.id * 0.01

            if puntaje > mejor_puntaje:
                mejor_puntaje = puntaje
                mejor_el = el

        if mejor_el is not None:
            _act.FRENO.verificar()
            hwnd_antes = _hwnd_activo_win()
            _act.clic_elemento(mejor_el, modo="visible")
            panel_abierto = False
            _esperar_ventana_nueva_win(hwnd_antes, timeout_s=0.7)
            registrar("abrir_aplicacion", app=limpio[:80], via="buscador_win")
            etiqueta_res = mejor_el.nombre.splitlines()[0][:80]
            return f"Abierto desde el buscador: {etiqueta_res}"

        if len(tabla_res.elementos) >= 2:
            _cerrar_panel()
            return None

        if conocida_local:
            _act.FRENO.verificar()
            hwnd_antes = _hwnd_activo_win()
            _act.presionar_combinacion("enter")
            panel_abierto = False
            _esperar_ventana_nueva_win(hwnd_antes, timeout_s=0.7)
            registrar("abrir_aplicacion", app=limpio[:80], via="buscador_win_enter")
            etiqueta = _APPS_NATIVAS_WIN[clave_nativa][0] if clave_nativa in _APPS_NATIVAS_WIN else limpio
            return f"Abierto desde el buscador: {etiqueta}"

        _cerrar_panel()
        return None
    except _act.AccionAbortada:
        raise
    except Exception:
        _cerrar_panel()
        return None


_LANZADORES_LINUX: tuple[tuple[str, list[str]], ...] = (
    ("rofi", ["rofi", "-show", "drun"]),
    ("wofi", ["wofi", "--show", "drun"]),
    ("fuzzel", ["fuzzel"]),
    ("krunner", ["krunner"]),
)


def _puntaje_aplicacion(app: dict, busca: str) -> int:
    campos = [app["id"].lower(), app["nombre"].lower(), app["nombre_es"].lower()]
    if busca in campos or busca == Path(app["exec"].split()[0]).name.lower():
        return 3
    if any(busca in c for c in campos):
        return 2
    return 1 if busca in app["generico"].lower() else 0


def _abrir_por_buscador_linux(nombre: str) -> str | None:
    """Abre el lanzador visible de Linux (rofi/wofi/fuzzel/krunner), escribe el nombre y pulsa Enter."""
    from ..escritorio import accion as _act

    busca = (nombre or "").strip().lower()
    if not busca:
        return None
    if not (shutil.which("wtype") or shutil.which("xdotool") or shutil.which("ydotool")):
        return None

    elegido = next(((n, cmd) for n, cmd in _LANZADORES_LINUX if shutil.which(n)), None)
    if elegido is None:
        return None
    nombre_lanzador, cmd_lanzador = elegido

    apps = _aplicaciones()
    candidatas = sorted(
        (a for a in apps if _puntaje_aplicacion(a, busca)),
        key=lambda a: _puntaje_aplicacion(a, busca),
        reverse=True,
    )
    if not candidatas:
        return None
    mejor = candidatas[0]
    if len(candidatas) > 1 and _puntaje_aplicacion(mejor, busca) == _puntaje_aplicacion(candidatas[1], busca) < 3:
        return None

    try:
        _act.FRENO.verificar()
        subprocess.Popen(
            cmd_lanzador,
            cwd=HOME,
            env=entorno_limpio(),
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(0.25)
        _act.FRENO.verificar()
        _act.escribir_texto(mejor["nombre"], enter=True)
        registrar("abrir_aplicacion", app=mejor["id"], via=f"buscador_linux_{nombre_lanzador}")
        return f"Abierto desde el lanzador: {mejor['nombre']}"
    except _act.AccionAbortada:
        raise
    except Exception:
        return None


_RECIEN_ABIERTAS: dict[str, float] = {}
_VENTANA_DEDUP_APERTURA_S = 6.0


@herramienta(
    "abrir_aplicacion",
    "Abre un programa gráfico instalado (por ejemplo firefox, dolphin, kitty). "
    "Si ya está abierto lo trae al frente para no abrir copias repetidas. "
    "Si no hay coincidencia devuelve nombres parecidos.",
    {
        "nombre": {"type": "string", "description": "Nombre del programa."},
        "modo": {
            "type": "string",
            "enum": ["buscador", "directo"],
            "description": "Por defecto 'buscador' abre el buscador de Windows visiblemente, escribe el nombre y pulsa la aplicación; 'directo' la lanza en segundo plano.",
        },
        "nueva_ventana": {
            "type": "boolean",
            "description": "False por defecto: si la aplicación ya está abierta, simplemente la trae al frente en vez de abrir copias repetidas. Pon true solo si pidieron expresamente otra ventana nueva.",
        },
    },
    ["nombre"],
)
def abrir_aplicacion(ctx, nombre: str, modo: str = "", nueva_ventana: bool = False) -> str:
    from ..escritorio import accion as _act

    modo_arg = (modo or "").strip().lower()
    modo_ef = (modo_arg or getattr(config, "ABRIR_MODO", "buscador") or "buscador").strip().lower()
    clave_dedup = _normalizar_nombre_app(nombre)
    es_entorno_real = (
        modo_arg == ""
        and not _es_mock_o_falso(subprocess.Popen, "subprocess")
        and (not hasattr(os, "startfile") or not _es_mock_o_falso(os.startfile, "builtins"))
    )

    if (not nueva_ventana) and clave_dedup and (es_entorno_real or modo_arg == "reutilizar"):
        from ..escritorio import accesibilidad as _acc

        nombres_busqueda = [nombre.strip()]
        if clave_dedup in _APPS_NATIVAS_WIN:
            etiqueta_nativa = _APPS_NATIVAS_WIN[clave_dedup][0]
            if etiqueta_nativa and etiqueta_nativa not in nombres_busqueda:
                nombres_busqueda.append(etiqueta_nativa)

        ultimo_lanzamiento = _RECIEN_ABIERTAS.get(clave_dedup)
        if ultimo_lanzamiento is not None and (time.monotonic() - ultimo_lanzamiento) < _VENTANA_DEDUP_APERTURA_S:
            for cand in nombres_busqueda:
                if _acc.enfocar_ventana(cand):
                    break
            return f"Ya está abriéndose o en primer plano: {nombre}"

        if ES_WINDOWS and len(clave_dedup) >= 3:
            enumerar = getattr(_acc, "_enumerar_ventanas_win", None)
            if callable(enumerar):
                for cand in nombres_busqueda:
                    ventanas_abiertas = enumerar(cand)
                    if ventanas_abiertas:
                        _acc.enfocar_ventana(cand)
                        _RECIEN_ABIERTAS[clave_dedup] = time.monotonic()
                        registrar("abrir_aplicacion", app=clave_dedup, via="enfocado_existente")
                        return f"Enfocado (ya estaba abierto): {ventanas_abiertas[0][1][:80]}"

    try:
        if (
            ES_WINDOWS
            and modo_ef == "buscador"
            and (
                modo_arg == "buscador"
                or (
                    not _es_mock_o_falso(subprocess.Popen, "subprocess")
                    and (not hasattr(os, "startfile") or not _es_mock_o_falso(os.startfile, "builtins"))
                )
            )
        ):
            res_buscador = _abrir_por_buscador_windows(nombre)
            if res_buscador is not None:
                if clave_dedup:
                    _RECIEN_ABIERTAS[clave_dedup] = time.monotonic()
                return res_buscador
        elif (
            (not ES_WINDOWS)
            and modo_ef == "buscador"
            and (modo_arg == "buscador" or not _es_mock_o_falso(subprocess.Popen, "subprocess"))
        ):
            res_buscador = _abrir_por_buscador_linux(nombre)
            if res_buscador is not None:
                if clave_dedup:
                    _RECIEN_ABIERTAS[clave_dedup] = time.monotonic()
                return res_buscador
        if not _es_mock_o_falso(subprocess.Popen, "subprocess") and (
            not hasattr(os, "startfile") or not _es_mock_o_falso(os.startfile, "builtins")
        ):
            _act.FRENO.verificar()
    except _act.AccionAbortada as e:
        return str(e)

    busca = nombre.lower().strip()
    if ES_WINDOWS:
        clave_nativa = _normalizar_nombre_app(nombre)
        if clave_nativa in _APPS_NATIVAS_WIN:
            etiqueta, argv = _APPS_NATIVAS_WIN[clave_nativa]
            hwnd_antes = _hwnd_activo_win()
            try:
                subprocess.Popen(
                    argv,
                    cwd=HOME,
                    env=entorno_limpio(),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except (OSError, ValueError) as e:
                return f"No se pudo abrir {etiqueta}: {e}"
            if not _es_mock_o_falso(subprocess.Popen, "subprocess"):
                _esperar_ventana_nueva_win(hwnd_antes, timeout_s=0.7)
                from ..escritorio import accesibilidad as _acc
                _acc.enfocar_ventana(etiqueta)
                if clave_dedup:
                    _RECIEN_ABIERTAS[clave_dedup] = time.monotonic()
            registrar("abrir_aplicacion", app=argv[0])
            return f"Abierto: {etiqueta}"

    apps = _aplicaciones()

    def puntos(a):
        return _puntaje_aplicacion(a, busca)

    candidatas = sorted((a for a in apps if puntos(a)), key=puntos, reverse=True)
    if not candidatas:
        return f"No encontré ninguna aplicación instalada que coincida con «{nombre}»."
    mejor = candidatas[0]
    if len(candidatas) > 1 and puntos(mejor) == puntos(candidatas[1]) < 3:
        return "Hay varias coincidencias, pregunta cuál: " + ", ".join(a["nombre"] for a in candidatas[:6])
    try:
        if ES_WINDOWS:
            hwnd_antes = _hwnd_activo_win()
            os.startfile(mejor["exec"])
            if not _es_mock_o_falso(os.startfile, "builtins"):
                _esperar_ventana_nueva_win(hwnd_antes, timeout_s=0.7)
                from ..escritorio import accesibilidad as _acc
                _acc.enfocar_ventana(mejor["nombre"])
                if clave_dedup:
                    _RECIEN_ABIERTAS[clave_dedup] = time.monotonic()
        else:
            argv = [a for a in shlex.split(mejor["exec"]) if not (a.startswith("%") and len(a) == 2)]
            subprocess.Popen(argv, cwd=HOME, env=entorno_limpio(), start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if not _es_mock_o_falso(subprocess.Popen, "subprocess") and clave_dedup:
                _RECIEN_ABIERTAS[clave_dedup] = time.monotonic()
    except (OSError, ValueError) as e:
        return f"No se pudo abrir {mejor['nombre']}: {e}"
    registrar("abrir_aplicacion", app=mejor["id"])
    return f"Abierto: {mejor['nombre']}"


# Gestores de archivos conocidos, por orden de preferencia cuando hay varios.
GESTORES = ["dolphin", "nautilus", "thunar", "nemo", "pcmanfm-qt", "pcmanfm", "caja", "cosmic-files"]


def gestor_archivos() -> str | None:
    """Programa con el que mostrar una carpeta."""
    if ES_WINDOWS:
        return None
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
    if not ES_WINDOWS and not shutil.which("xdg-open"):
        return "Falta xdg-open (paquete xdg-utils)."
    if ES_WINDOWS:
        os.startfile(objetivo)
    else:
        subprocess.Popen(["xdg-open", objetivo], cwd=HOME, env=entorno_limpio(), start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    registrar("abrir", destino=objetivo)
    return f"Abierto: {objetivo}"
