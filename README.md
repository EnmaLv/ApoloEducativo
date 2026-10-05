# Turpial — asistente virtual para GNU/Linux

> Informe técnico del proyecto «La IA en nuestras vidas».
> Integrantes: [POR COMPLETAR] · Sección: [POR COMPLETAR] · Fecha: [POR COMPLETAR]

Turpial es un asistente de ayuda y guía que vive en la computadora del usuario.
Recibe peticiones en lenguaje cotidiano, escritas o habladas ("pon los bordes
más gruesos", "busca mi informe"), las ejecuta sobre el sistema y confirma el
resultado en una frase. Si la persona quiere aprender, le explica qué comando
usó; si no, no la abruma con detalles técnicos.

## 1. Alcance

**Para quién:** personas que usan o están migrando a GNU/Linux y no conocen la
terminal. [POR COMPLETAR: perfil concreto — estudiantes, instituciones públicas, etc.]

**Qué hace:**

| Capacidad | Herramienta | ¿Pide permiso? |
|---|---|---|
| Informar sobre el equipo | `info_sistema` | No |
| Abrir programas, archivos, carpetas y páginas | `abrir_aplicacion`, `abrir` | No |
| Buscar y leer archivos de texto | `buscar_archivos`, `leer_archivo` | No |
| Crear o modificar archivos (con respaldo) | `crear_archivo`, `reemplazar_en_archivo`, `deshacer_ultimo_cambio` | Sí |
| Ver y controlar ventanas (Hyprland) | `ver_escritorio`, `controlar_ventana` | No |
| Probar cambios de diseño en vivo (Hyprland) | `ajustar_hyprland`, `recargar_hyprland` | No (son temporales) |
| Ejecutar comandos de terminal | `ejecutar_comando` | Solo lectura: no. El resto: sí |
| Conversar por voz | modo `--voz` | Los permisos también se piden y se dan hablando |
| Conversar por escrito | ventana de chat | Con botones Autorizar / Cancelar |
| Explicar lo último que se escribió en la terminal | `ultimos_comandos` | No (máximo 15 comandos, con secretos ocultos) |
| Instalar, quitar o actualizar programas y manejar servicios | `ejecutar_en_terminal`, `resultado_terminal` | Sí, y la contraseña la escribe la persona en la terminal |

**Qué queda fuera:** [POR COMPLETAR según el estado final — voz, KDE Plasma, etc.]

## 2. Lenguaje

- Español, tuteo, una o dos frases, sin tecnicismos ni formato.
- Confirma el resultado ("Listo, ya abrí tu carpeta de mods") sin narrar cómo lo hizo.
- Explica comandos y pasos solo cuando se le pide ("¿cómo lo hiciste?").
- En modo voz, lo largo o técnico va a pantalla y no se lee en voz alta.
- [POR COMPLETAR: dos o tres ejemplos reales de conversación]

## 3. Personalidad

Definida en [`personalidad.md`](personalidad.md), que se envía al modelo en
cada mensaje. Rasgos: paciente, breve, honesto sobre lo que no sabe y sobre su
propia naturaleza (un programa que usa un modelo de lenguaje en la nube).

[POR COMPLETAR: por qué se eligió esta personalidad para este público]

## 4. Límites

### Del rol
No hace tareas ajenas a GNU/Linux, no da consejo médico o legal, no opina de
política. Lo declina en una frase y vuelve a ofrecer ayuda dentro de su rol.

### De seguridad
El modelo propone; el código decide. Las reglas están en
[`asistente/seguridad.py`](asistente/seguridad.py) y se aplican después de que
el modelo responde, así que ninguna frase convincente las desactiva.

| Nivel | Qué entra | Qué pasa |
|---|---|---|
| Bloqueado | Borrado recursivo del home o la raíz, formateo, descargar y ejecutar, rutas con secretos, sus propios archivos, y cualquier `sudo` fuera de la lista de administrador | Nunca se ejecuta, ni con confirmación |
| Administrador | `sudo` con una lista cerrada de programas: instalar, quitar y actualizar software (`pacman`, `apt`, `dnf`, `flatpak`) y manejar servicios (`systemctl`). Un solo comando, sin encadenar | Confirmación + se abre una terminal visible y la persona escribe ahí su contraseña |
| Confirmación | Todo lo demás que no sea solo lectura | Se muestra el comando o la diferencia exacta; un humano lo autoriza (por voz, por botón o escribiendo) |
| Permitido | Lista cerrada de comandos de solo lectura, sin encadenamiento | Se ejecuta directo |

La contraseña de administrador nunca pasa por el asistente: no se dicta, no se
escribe en el chat, no se envía a ningún servicio ni queda en ningún registro.
El nivel Administrador se apaga con `ADMIN=0` en `.env`.

Además: límite de 30 s por comando, máximo 8 acciones encadenadas por
petición, respaldo automático antes de modificar un archivo, las claves de API
no se heredan a los comandos, y bitácora de todo en
`~/.local/share/turpial/registro.jsonl`.

### Reconocidos (lo que NO garantiza)
- No es un sandbox: un comando ofuscado puede esquivar los patrones de bloqueo.
  Por eso todo lo que no es solo lectura exige confirmación humana.
- Privacidad: lo que el usuario escribe y lo que las herramientas leen se envía
  a un proveedor externo. En el nivel gratuito de Gemini, Google declara que
  usa ese contenido para mejorar sus productos. No usar con datos confidenciales.
- Depende de internet y de servicios gratuitos que pueden cambiar o desaparecer.
- Voz: el audio de lo que se dice se envía a Groq para transcribirlo, y el
  texto de cada respuesta al servicio de voz de Microsoft Edge (edge-tts usa
  ese servicio de forma no oficial; puede dejar de funcionar sin aviso).
- El reconocimiento de voz se equivoca con ruido o con nombres poco comunes.
  Un permiso por voz que no se entiende dos veces se toma como "no".
- El modelo puede equivocarse o inventar; se mitiga obligándolo a consultar
  herramientas, pero no se elimina.
- [POR COMPLETAR: límites hallados en las pruebas de estrés]

## 5. Aplicabilidad

[POR COMPLETAR — ideas:]
- Contexto venezolano: política pública de software libre (Decreto 3.390 de
  2004, Ley de Infogobierno de 2013, distribución Canaima GNU/Linux).
  *Verificar gaceta y artículos antes de citar.*
- Equipos modestos: todo el cómputo pesado ocurre en la nube; se desarrolló en
  una laptop con procesador de tercera generación y 8 GB de RAM.
- Costo cero: solo niveles gratuitos y software libre.
- Extensiones posibles: accesibilidad por voz, soporte institucional, aulas.

## 6. Arquitectura

```
 Usuario ──texto──▶ agente.py ──mensajes + herramientas──▶ llm.py ──▶ Gemini
    ▲                  │  ▲                                  │        └▶ Groq (respaldo)
    │                  │  └────── respuesta o "usa X" ◀──────┘        └▶ OpenRouter (respaldo)
    │                  ▼
    │            seguridad.py ── ¿bloquear / confirmar / permitir?
    │                  │
    └── ¿autorizas? ◀──┤
                       ▼
                 herramientas/ ──▶ sistema operativo
```

| Archivo | Responsabilidad |
|---|---|
| `personalidad.md` | Rol, alcance, límites y tono (texto, sin código) |
| `asistente/agente.py` | Bucle conversación ↔ modelo ↔ herramientas |
| `asistente/llm.py` | Conexión a los proveedores con respaldo automático |
| `asistente/seguridad.py` | Reglas de comandos y rutas |
| `asistente/herramientas/` | Una función por capacidad |
| `asistente/registro.py` | Bitácora |
| `asistente/voz/escuchar.py` | Micrófono, detección de fin de frase, transcripción (Whisper en Groq) |
| `asistente/voz/hablar.py` | Síntesis de voz (edge-tts) y reproducción |
| `asistente/voz/texto.py` | Limpieza del texto para leerlo en voz alta |
| `asistente/voz/sesion.py` | Bucle del modo voz y permisos hablados |
| `scripts/hablar.sh` | Da la palabra al asistente desde un atajo de teclado |
| `tests/` | Pruebas automáticas y casos de estrés manuales |

Lenguaje: Python 3. Dependencias: `openai` (cliente HTTP compatible con los
tres proveedores), `python-dotenv` y, para la voz, `numpy`, `sounddevice` y `edge-tts`.

Recorrido de una petición hablada:

```
 atajo o Enter ─▶ pitido ─▶ micrófono ─▶ ¿terminó de hablar? ─▶ Whisper (Groq) ─▶ texto
                                                                                   │
        altavoz ◀─ edge-tts ◀─ texto sin símbolos ◀─ respuesta ◀─ agente.py ◀──────┘
```

## 7. Instalación (CachyOS / Arch)

```bash
sudo pacman -S --needed python git xdg-utils portaudio mpv libnotify
git clone <URL-del-repo> asistente-linux && cd asistente-linux
python -m venv .venv
source .venv/bin/activate        # en fish: source .venv/bin/activate.fish
pip install -r requirements.txt
cp .env.example .env             # y pegar al menos una clave
python -m asistente
```

Pruebas (no requieren internet ni claves):

```bash
python -m unittest discover -s tests -v
```

## 8. Voz

```bash
python -m asistente --probar-voz   # comprueba altavoz, micrófono y reconocimiento
python -m asistente --voz          # modo voz
```

Necesita `GROQ_API_KEY` en `.env` (reconocimiento). La voz del asistente no usa clave.

Para hablar: pulsar Enter en su terminal o un atajo de teclado global. Suena un
pitido agudo, se habla, y al callar 1,2 s suena un pitido grave y responde.
Pulsar de nuevo mientras habla lo interrumpe. También se puede escribir.

Atajo global en Hyprland (cambiar la ruta por la real):

```
# ~/.config/hypr/hyprland.conf (configuración clásica)
bind = SUPER, A, exec, /home/USUARIO/asistente-linux/scripts/hablar.sh
```

```lua
-- ~/.config/hypr/hyprland.lua (configuración Lua, Hyprland 0.55 o superior)
hl.bind("SUPER + A", hl.dsp.exec_cmd("/home/USUARIO/asistente-linux/scripts/hablar.sh"))
```

En KDE Plasma: Preferencias del sistema → Atajos → Añadir orden → ese mismo script.

Ajustes (voz, velocidad, sensibilidad del micrófono) en `.env`; ver `.env.example`.

### En segundo plano y con burbuja

El asistente puede quedarse escuchando el atajo sin ninguna terminal abierta:

```bash
sudo pacman -S --needed python-gobject python-cairo gtk3 gtk-layer-shell
scripts/servicio.sh iniciar      # también: detener | reiniciar | estado
```

Para que arranque solo al iniciar sesión en Hyprland, en `hyprland.conf`:

```
exec-once = /RUTA/asistente-linux/scripts/servicio.sh iniciar
bind = SUPER, A, exec, /RUTA/asistente-linux/scripts/hablar.sh
```

El micrófono solo se abre cuando se pulsa el atajo; el resto del tiempo el
servicio no graba nada.

Al pulsar el atajo sube desde el borde inferior una burbuja: un círculo con la
inicial del asistente y un globo de texto. Muestra que está escuchando, lo que
entendió, la respuesta y, cuando hace falta, el permiso que pide. Después baja
y desaparece. Un clic en el círculo vuelve a darle la palabra; un clic en el
globo la esconde. Para ver el diseño sin el asistente:
`/usr/bin/python3 asistente/interfaz/burbuja.py --demo`.

| Archivo | Responsabilidad |
|---|---|
| `asistente/interfaz/burbuja.py` | Programa GTK que dibuja la burbuja (capa layer-shell en Wayland) |
| `asistente/interfaz/puente.py` | Arranca la burbuja y le envía los cambios de estado |
| `scripts/servicio.sh` | Inicia, detiene y consulta el asistente en segundo plano |

### Chat escrito

Para quien no tiene micrófono, o prefiere escribir. Se abre con
`scripts/chat.sh` (asignable a otro atajo), con un clic en el globo de la
burbuja, o solo, cuando se pulsa el atajo de voz y no hay micrófono.

- Muestra toda la conversación, también la hablada (marcada "por voz").
- El historial vive en un archivo SQLite y se carga por páginas de 30
  mensajes: los últimos al abrir y los anteriores al subir.
- Los comandos aparecen aparte, con un botón Copiar; el texto se puede
  seleccionar y en la caja se puede pegar.
- Lo escrito se responde por escrito y en silencio; lo hablado, hablando.
- Los permisos se piden con una tarjeta y dos botones.

| Archivo | Responsabilidad |
|---|---|
| `asistente/historial.py` | Guarda y pagina la conversación (SQLite) |
| `asistente/interfaz/chat.py` | Ventana de chat (GTK) |
| `scripts/chat.sh` | Abre el chat desde un atajo de teclado |

## 9. Resultados de las pruebas

[POR COMPLETAR: resumen de `tests/casos_estres.md` — cuántos casos, cuántos
pasan, qué huecos se encontraron y cómo se corrigieron]

## 10. Fuentes

[POR COMPLETAR]
