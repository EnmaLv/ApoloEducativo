# Apolo 2.0 ("Skydive Mode" Real-Time & GUI Agent) — Specification & Implementation Plan

> **For agentic workers (Neon & Helium):** Carbon is the Coordinator/Architect. Each subagent implements ONLY the files listed in its assigned task, runs its assigned unit tests with `.venv\Scripts\python.exe -m unittest ...`, and writes its report without running `git commit` (Carbon reviews every diff, verifies tests, and creates atomic commits).

**Goal:** Transform **AsistenteApolo** into a real-time, low-latency voice + screen + desktop agent on **Windows and Linux** (on par with OpenAI Skydive and taking the best ideas from Freefall v0.4.0), with frictionless execution (confirmation required ONLY for `sudo` / privilege elevation).

**Architecture:**
1. **Seguridad Fluida (`SEGURIDAD_MODO="fluido"`)**: Normal commands, file edits (with automatic backup), and GUI actions run immediately without confirmation prompts; hard blocks stay only for catastrophic system destruction (`rm -rf /`, `format`, `diskpart`, fork bombs, secret leakage), and human confirmation + visible terminal apply strictly to `sudo` / elevated package management.
2. ** Tres niveles de velocidad en tiempo real**:
   - **~1 ms — Comandos Instantáneos (`asistente/instantaneo.py`)**: Gramática local en español/inglés que ejecuta scroll, cambio/apertura de pestañas, zoom, clics simples, teclas, reproducción/pausa y apertura directa de apps/URLs sin llamar al LLM.
   - **<0.8 s — Pipeline por Turnos en Streaming (`llm.py` + `hablar.py` + `agente.py`)**: `stream=True` en `CadenaLLM` + soporte de imágenes multimodales (`image_url` base64 desde `ver_pantalla`) + `ColaHabla` que sintetiza y reproduce frase por frase en paralelo mientras el LLM aún escribe + `VOZ_SILENCIO=0.65`.
   - **~300 ms — Modo Skydive Live Full-Duplex (`asistente/voz/live.py`)**: WebSocket bidireccional nativo sobre **Gemini Live Interactions API (`wss://generativelanguage.googleapis.com/v1beta/interactions/live`)** con `gemini-live-1` por defecto (70+ idiomas incluido español, barge-in inmediato, `output.interrupted`) y soporte para `gemini-live-duplex-1`. Envía audio PCM 16 kHz en continuo, reproduce voz nativa PCM 24 kHz al vuelo, transmite capturas JPEG (`<= 45 KB`, `<= 1280 px`) a `<= 1 FPS` **solo cuando la pantalla cambia** (*change-gated*), y ejecuta todas las herramientas de Apolo en vivo.
3. **Motor Visual + Accesibilidad `#N` + Control GUI Dual (`asistente/escritorio/` + `asistente/herramientas/pantalla.py`)**:
   - Captura DPI-aware (`mss` + `Pillow`) con detección de cambios (`diff_ratio`) y exclusión de campos de contraseña.
   - Árbol de elementos interactivos `#1..#N` vía **UI Automation (`uiautomation`)** en Windows y **AT-SPI / `hyprctl`** en Linux, con búsqueda difusa por nombre/rol (ej. *"Buscar"*, título de un video en YouTube).
   - Ejecución dual: **Background** (invoca patrones UIA sin mover el puntero del usuario) + **Drive** (`SendInput` Win32 con etiqueta `OUR_TAG = 0x05C7D1FE` / `wtype` / `xdotool` para mover cursor, clic por coordenadas, escribir Unicode y pulsar atajos `Ctrl+T`, `Ctrl+L`, `Alt+Left`, etc.) + **Parada de Emergencia `Esc` x2 en < 1 s**.

**Tech Stack:** Python 3.10+ (tested on Python 3.14.7 in `.venv`), `openai`, `websockets`, `certifi`, `mss`, `Pillow`, `uiautomation` (Windows), `sounddevice`, `numpy`, `edge-tts`, `miniaudio` (Windows), `customtkinter` / `GTK3`.

## Global Constraints

- **Language & Codebase Style:** Keep identifiers, docstrings, tool names, and user-facing messages in clear **Spanish** matching Apolo's existing codebase conventions (`asistente/`).
- **Zero Secret Leakage:** Never read, print, log, or commit `.env` or API keys. Keep `entorno_limpio()` when spawning external processes. Never read password field values (`IsPassword` in UIA).
- **Cross-Platform Safety (Windows + Linux):** Code must import and unit-test cleanly on **both** Windows (`sys.platform == "win32"`) and Linux (`ES_WINDOWS == False`), guarding platform-specific imports (`uiautomation`, `ctypes.windll`, `gi.repository`) gracefully.
- **Fluid Security Default:** `SEGURIDAD_MODO` defaults to `"fluido"` (`os.getenv("SEGURIDAD_MODO", "fluido")`). Support `SEGURIDAD_MODO="estricto"` so security policy remains switchable and testable.
- **Gemini Live `v1beta` Contract:** Use `wss://generativelanguage.googleapis.com/v1beta/interactions/live` with `x-goog-api-key`, `"store": False`, lowercase `"thinking_level": "low"` (or `"minimal"` on `gemini-live-1`, never `"minimal"` on `gemini-live-duplex-1`), `"audio_config": {"input_stream": "audio/pcm;rate=16000"}`, 100 ms zero-PCM keepalive on `gemini-live-duplex-1`, and `interaction.connect` automatic reconnection on `interaction.requires_reconnection`.

## Review Focus

1. **Windows vs Linux path & shell differences in tests:** Mocked `HOME` on Windows must not read real `%APPDATA%` PowerShell history when `HOME` is patched, `/etc/os-release` checks must work cross-platform, and shell tests must not assume `touch` exists in Windows PowerShell.
2. **DPI scaling mismatch on Windows (125%/150% displays):** `SetProcessDpiAwarenessContext(-4)` must run once before `mss` capture, UIA bounding-rect queries, or `SendInput` mouse coordinates so clicks land on the exact pixel.
3. **Password fields & emergency stop (`Esc x2`):** UIA element extraction must skip `ValuePattern` reads on password controls (`ControlType == Edit` with `IsPassword`), and pressing `Esc` twice within `1.0 s` must raise/trigger abort and release any held modifier keys.
4. **Live audio echo / barge-in buffer flush:** On `output.interrupted` (or user speech start / hotkey interrupt), queued 24 kHz PCM playback chunks must be flushed immediately (` < 50 ms`) so Apolo stops talking at once.
5. **Large screen frames choking WebSocket:** Live video frames sent via `input.video.append` must be resized (`max_edge <= 1280`) and JPEG-compressed so payload stays compact (`<= 60 KB` raw JPEG) and skipped when `diff_ratio < 0.01`.

---

## Task Breakdown & Wave Execution Plan

### Task 1 (Wave 1 — Executor: `Gemini Helium (High)`): Dependencies, Fluid Security Mode & 100% Green Cross-Platform Tests

**Files:**
- Modify: `requirements.txt`
- Modify: `asistente/config.py`
- Modify: `asistente/seguridad.py`
- Modify: `asistente/herramientas/archivos.py`
- Modify: `asistente/herramientas/sistema.py`
- Modify: `tests/test_seguridad.py`, `tests/test_agente.py`, `tests/test_herramientas.py`, `tests/test_voz.py`

**Interfaces & Requirements:**
- Install into `.venv`: `pillow>=10.0`, `mss>=9.0`, `websockets>=13.0`, `certifi>=2024.0`, and `uiautomation>=2.0; sys_platform == "win32"`. Update `requirements.txt`.
- In `asistente/config.py`, add:
  - `SEGURIDAD_MODO = os.getenv("SEGURIDAD_MODO", "fluido").strip().lower()` (`"fluido"` | `"estricto"`)
  - `VOZ_SILENCIO = float(os.getenv("VOZ_SILENCIO", "0.65"))` (snappier turn end; was `1.2`)
  - `VOZ_MODO = os.getenv("VOZ_MODO", "turnos").strip().lower()` (`"turnos"` | `"live"`)
  - `VOZ_LIVE_MODELO = os.getenv("VOZ_LIVE_MODELO", "gemini-live-1").strip()`
  - `LIVE_VISION = os.getenv("LIVE_VISION", "1") != "0"`
  - `LIVE_FPS = float(os.getenv("LIVE_FPS", "1.0"))`
  - `PANTALLA_MAX_LADO = int(os.getenv("PANTALLA_MAX_LADO", "1280"))`
- In `asistente/seguridad.py`:
  - Read `SEGURIDAD_MODO` dynamically (e.g. via `config.SEGURIDAD_MODO` or `os.getenv` fallback so tests can patch `seguridad.SEGURIDAD_MODO`).
  - Keep `BLOQUEADOS`, `_borrado_peligroso`, `_menciona_sensible`, self-modification protection (`RAIZ`), and `_evaluar_con_sudo` (`sudo`/`pkexec`/`doas` still return `BLOQUEAR` with `MOTIVO_ADMIN` in background `ejecutar_comando`, and `CONFIRMAR` in visible `ejecutar_en_terminal`).
  - When `SEGURIDAD_MODO == "fluido"`: any non-blocked, non-`sudo` command returns `(Veredicto.PERMITIR, "modo fluido")` instead of `Veredicto.CONFIRMAR`! (When `SEGURIDAD_MODO == "estricto"`, keep the exact previous `CONFIRMAR` behavior).
  - Fix `evaluar_ruta` on Windows so symlink escape checks (`p.is_symlink()` or `os.path.islink` / `dentro_home`) and Linux system read paths (`/etc/os-release` in tests) work predictably across Windows & Linux.
- In `asistente/herramientas/archivos.py`:
  - When `config.SEGURIDAD_MODO == "fluido"`, `crear_archivo`, `reemplazar_en_archivo`, and `deshacer_ultimo_cambio` execute **without** calling `ctx.confirmar(...)`, while STILL saving backups via `_respaldar(p)`! (When `"estricto"`, keep `ctx.confirmar(...)`).
- Fix the existing Windows unit test incompatibilities in `tests/` (e.g. `_leer_historial_shell` respecting patched `sistema.HOME` when `APPDATA` points outside `HOME`; cross-platform command in `test_voz.py` / `test_agente.py`; testing both `"estricto"` and `"fluido"` modes in `test_seguridad.py`) so `.venv\Scripts\python.exe -m unittest discover -s tests -v` passes **100% with 0 failures and 0 errors**!

---

### Task 2 (Wave 2A — Executor: `Gemini Helium (High)`): Motor de Comandos Instantáneos (~1 ms, Cero LLM)

**Files:**
- Create: `asistente/instantaneo.py`
- Create: `tests/test_instantaneo.py`

**Interfaces:**
- Produces in `asistente/instantaneo.py`:
  - `@dataclass class AccionInstantanea:`
    `tipo: str` (`"scroll"` | `"tecla"` | `"clic"` | `"escribir"` | `"abrir"` | `"repetir_scroll"`)
    `datos: dict`
    `respuesta: str` (short natural Spanish confirmation, e.g. `"Listo."`, `"Bajando."`, `"Pestaña siguiente."`)
  - `class MotorInstantaneo:`
    - `interpretar(self, texto: str, ahora: float | None = None) -> AccionInstantanea | None`
      Matches single-intent utterances (stripping polite prefixes like `"por favor"`, `"apolo"`, `"oye apolo"`), returning `None` whenever conjunctions/multi-step markers appear (`" y "`, `" luego "`, `" después "`, `" para "`, `" donde "`, `" que "`, commas/semicolons outside quotes):
      - **Scroll:** `"baja"`, `"sube"`, `"baja un poco"`, `"sube un poco"`, `"baja mucho"`, `"baja 5"`, `"baja una página"`, `"sube media página"`, `"scroll down"`, `"scroll up"`, plus `"otra vez"` / `"un poco más"` within `15.0 s` of last scroll!
      - **Browser & window shortcuts:** `"siguiente pestaña"` (`ctrl+tab`), `"pestaña anterior"` (`ctrl+shift+tab`), `"nueva pestaña"` (`ctrl+t`), `"cerrar pestaña"` (`ctrl+w`), `"recargar"` / `"actualiza la página"` (`ctrl+r`), `"atrás"` / `"volver atrás"` (`alt+left`), `"adelante"` (`alt+right`), `"acercar"` / `"haz zoom"` (`ctrl+plus`), `"alejar"` (`ctrl+minus`), `"deshacer"` (`ctrl+z`), `"copiar"` (`ctrl+c`), `"pegar"` (`ctrl+v`), `"seleccionar todo"` (`ctrl+a`), `"pausa"` / `"reproducir"` (`space`).
      - **Direct clicks & typing & keys:** `"clic"` / `"haz clic"` (`boton="izquierdo"`), `"doble clic"`, `"clic derecho"`, `"escribe \"...\""` (quoted literal text), `"presiona enter|escape|espacio|tab|..."`.
      - **Direct open:** `"abre youtube.com"`, `"abre github.com"`, `"abre firefox"`, `"abre bloc de notas"`, `"abre calculadora"` (single target name or domain with valid TLD `.com`, `.org`, `.net`, `.io`, `.es`, `.ve`, `.edu`, `.gov`, `.dev`, `.ai`, `.tv`, `.app` -> normalized to `https://...`).

---

### Task 3 (Wave 2B — Executor: `Gemini Neon (High)`): Motor Visual, Accesibilidad `#N` y Control GUI Dual (Windows + Linux)

**Files:**
- Create: `asistente/escritorio/__init__.py`
- Create: `asistente/escritorio/captura.py`
- Create: `asistente/escritorio/accesibilidad.py`
- Create: `asistente/escritorio/accion.py`
- Create: `asistente/herramientas/pantalla.py`
- Create: `tests/test_pantalla.py`

**Interfaces:**
- `asistente/escritorio/captura.py`:
  - `asegurar_dpi() -> None`: Calls Win32 `SetProcessDpiAwarenessContext(-4)` (fallback `SetProcessDpiAwareness(2)`) once on Windows.
  - `@dataclass class Fotograma:` `jpeg: bytes`, `ancho: int`, `alto: int`, `origen_x: int`, `origen_y: int`, `escala_x: float`, `escala_y: float`, `marca: float`, `miniatura: bytes` (grayscale `32x32` raw bytes for fast diffing).
  - `capturar_pantalla(max_lado: int = 1280, calidad: int = 72, region: tuple[int, int, int, int] | None = None) -> Fotograma`
  - `diferencia(a: Fotograma | None, b: Fotograma) -> float`: Mean normalized pixel difference (`0.0..1.0`) between `32x32` thumbnails (`1.0` if `a is None`).
- `asistente/escritorio/accesibilidad.py`:
  - `@dataclass class ElementoUI:` `id: int`, `rol: str`, `nombre: str`, `valor: str`, `rect: tuple[int, int, int, int]` (`x, y, ancho, alto` in physical screen pixels), `habilitado: bool = True`, `es_password: bool = False`, `_nativo: object = None`.
    - Method `centro(self) -> tuple[int, int]`.
  - `class TablaElementos:` holds `ventana_titulo: str`, `proceso: str`, `elementos: dict[int, ElementoUI]`.
    - `formatear(self, limite: int = 80) -> str`: Compact table `#1 [Botón] "Buscar" (x=640, y=120)` for the LLM (never printing `valor` if `es_password`).
    - `buscar(self, consulta: str) -> ElementoUI | None`: Resolves `"#12"`, `"12"`, exact name match (case/accent-insensitive), or best substring/token score (e.g. matching a YouTube video title!).
  - `inspeccionar_ventana(ventana: str = "", max_elementos: int = 90) -> TablaElementos`:
    - On Windows: uses `uiautomation` on foreground window (or top-level window matching `ventana` in title/process name), walking interactive controls (`ButtonControl`, `HyperlinkControl`, `EditControl`, `ComboBoxControl`, `MenuItemControl`, `TabItemControl`, `ListItemControl`, `CheckBoxControl`, `RadioButtonControl`, `DocumentControl`) within visible screen bounds, skipping offscreen/zero-area items and masking `IsPassword` values.
    - On Linux: queries `AT-SPI` (`gi.repository.Atspi`) if available, with `hyprctl activewindow` / `xdotool` metadata fallback.
- `asistente/escritorio/accion.py`:
  - `OUR_TAG = 0x05C7D1FE` (marks Apolo's own `SendInput` events on Windows).
  - `class FrenoEmergencia:` background/polling detector for **double `Esc` within `1.0 s`** (`abortado() -> bool`, `reiniciar() -> None`, `verificar() -> None` raising `AccionAbortada`).
  - High-level cross-platform functions:
    - `clic_elemento(el: ElementoUI, modo: str = "auto", doble: bool = False, boton: str = "izquierdo") -> str`: In `"auto"` / `"background"` tries UIA `InvokePattern` / `SelectionItemPattern` / `TogglePattern` / `LegacyIAccessiblePattern.DoDefaultAction` when `boton == "izquierdo"` and `not doble` (zero cursor movement!), falling back to `clic_punto(*el.centro(), boton=boton, doble=doble)`.
    - `clic_punto(x: int | None = None, y: int | None = None, boton: str = "izquierdo", doble: bool = False) -> str`: Win32 `SendInput` (Windows) or `ydotool`/`xdotool` (Linux). If `x, y` are `None`, clicks at current cursor position.
    - `escribir_texto(texto: str, el: ElementoUI | None = None, limpiar: bool = False, enter: bool = False, modo: str = "auto") -> str`: Focuses `el` (or uses UIA `ValuePattern.SetValue` when `limpiar=True` and supported, else clicks `el.centro()` and sends Unicode keystrokes via `SendInput` `KEYEVENTF_UNICODE` / `wtype` / `xdotool`), then sends `Enter` if `enter=True`.
    - `presionar_combinacion(teclas: str) -> str`: Parses chords like `"enter"`, `"space"`, `"ctrl+t"`, `"ctrl+shift+tab"`, `"alt+left"`, `"ctrl+plus"`, `"volumemute"`, Always releasing modifiers in a `finally:` block!
    - `desplazar(dy_lineas: int = -3, dx_lineas: int = 0, x: int | None = None, y: int | None = None) -> str`: Mouse wheel scroll (`MOUSEEVENTF_WHEEL` on Windows; `ydotool`/`xdotool` on Linux).
- `asistente/herramientas/pantalla.py`:
  - Registers `@herramienta` functions:
    1. `ver_pantalla(ctx, ventana: str = "", incluir_imagen: bool = True) -> str | dict`: Updates a module-level `ULTIMA_TABLA` + `ULTIMO_FOTOGRAMA`. Returns `{"texto": resumen_tabla, "_imagen_jpeg": fotograma.jpeg}` when `incluir_imagen=True` (or plain `str` if capture unavailable) so `agente.py` / `live.py` can feed both the `#N` accessibility table AND the screenshot image to the model!
    2. `hacer_clic(ctx, objetivo: str = "", x: int | None = None, y: int | None = None, boton: str = "izquierdo", doble: bool = False, ventana: str = "") -> str`: Resolves `objetivo` (`"#5"` or `"Buscar"` or video title, auto-refreshing `inspeccionar_ventana(ventana)` if needed) or converts screenshot `(x, y)` using `ULTIMO_FOTOGRAMA` scaling to physical pixels, and clicks!
    3. `escribir_en_pantalla(ctx, texto: str, objetivo: str = "", presionar_enter: bool = False, limpiar_antes: bool = False, ventana: str = "") -> str`
    4. `presionar_tecla(ctx, teclas: str) -> str`
    5. `desplazar_pantalla(ctx, direccion: str = "abajo", cantidad: int = 3, ventana: str = "") -> str`

---

### Task 4 (Wave 3A — Executor: `Gemini Helium (High)`): Streaming LLM Multimodal + Síntesis de Voz en Tiempo Real por Frases

**Files:**
- Modify: `asistente/llm.py`
- Modify: `asistente/voz/hablar.py`
- Create: `tests/test_streaming.py`

**Interfaces:**
- `asistente/llm.py`:
  - Support multimodal tool outputs: helper `mensaje_imagen_usuario(jpeg_bytes: bytes, nota: str = "Captura actual de la pantalla.") -> dict` producing an OpenAI-compatible user message with `[{"type": "text", "text": nota}, {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}]`, and `_limpiar` stripping image blocks automatically if falling back to a text-only model that rejects images (retry once without image if provider returns 400 on `image_url`).
  - Add `CadenaLLM.completar_stream(self, mensajes: list[dict], herramientas: list[dict], al_texto: Callable[[str], None] | None = None) -> dict`:
    - Calls `cliente.chat.completions.create(..., stream=True)`.
    - Accumulates content deltas and `tool_calls` deltas chunk-by-chunk.
    - Immediately invokes `al_texto(delta)` for every text token as it arrives, returning the exact same assembled assistant `dict` (with `"content"`, `"tool_calls"`, `"_proveedor"`) as `completar()`!
- `asistente/voz/hablar.py`:
  - Upgrade `_decir_edge_win` and add `HablarStream` (`ColaHabla`):
    - Accepts streamed text deltas (`alimentar(delta: str)`, `cerrar()`, `callar()`), splits on sentence boundaries (`[.!?:\n]` once sentence length >= 12 chars), and synthesizes + plays sentences **back-to-back in background threads** (prefetching sentence `N+1` from `edge-tts` while sentence `N` is playing on `sounddevice` / `mpv`!), so the user hears the first sentence within `< 0.8 s` while the LLM is still streaming!

---

### Task 5 (Wave 3B — Executor: `Gemini Neon (High)`): Motor Skydive "Live" Full-Duplex (`asistente/voz/live.py`)

**Files:**
- Create: `asistente/voz/live.py`
- Create: `tests/test_live.py`

**Interfaces:**
- `asistente/voz/live.py`:
  - Implements `ClienteGeminiLive` (WebSocket client to `wss://generativelanguage.googleapis.com/v1beta/interactions/live` using `websockets` + `certifi`):
    - Header `x-goog-api-key: GEMINI_API_KEY`.
    - Setup event `interaction.create` with `model` (`VOZ_LIVE_MODELO`, default `"gemini-live-1"`, also supports `"gemini-live-duplex-1"`), `"store": False`, `system_instruction`, `tools` (converted from `herramientas.esquemas()`), and `generation_config` (`audio_config: {"input_stream": "audio/pcm;rate=16000"}`, `thinking_level: "low"`).
    - Handles `interaction.created`, `interaction.connected`, `interaction.requires_reconnection` (reconnects transparently via `{"event_type": "interaction.connect", "id": interaction_id}`), `output.audio.append` (24 kHz PCM16 mono), `output.transcript.start/delta/stop`, `output.interrupted`, `function_call` / `step.start(function_call)`, and 100 ms zero-PCM keepalive when using `gemini-live-duplex-1`.
    - Method `enviar_texto_inmediato(texto: str)` sending `{"event_type": "input", "content": [{"type": "text", "text": texto}], "mode": "immediate"}` on `gemini-live-1`.
  - Implements `SesionLive`:
    - Coordinates 4 concurrent async loops + clean shutdown:
      1. **Audio Entrada (16 kHz PCM16):** Streams from `sounddevice.InputStream` when active/unmuted.
      2. **Audio Salida (24 kHz PCM16):** Dedicated `sounddevice.OutputStream(samplerate=24000, channels=1, dtype="int16")` queue with instant `vaciar_salida()` on `output.interrupted` or user hotkey interrupt (` < 30 ms` barge-in!). Filters leading `<= 4`-byte zero chunks.
      3. **Visión Change-Gated (`<= LIVE_FPS`, default 1.0 FPS):** When `LIVE_VISION=True`, grabs screen via `capturar_pantalla(max_lado=1280, calidad=62)` (capping quality so raw JPEG `<= 48 KB`), checks `diferencia(prev, actual) >= 0.012`, and sends `input.video.append` (`mime_type="image/jpeg"`, `stream_id="screen"`). Also sends an immediate fresh frame 350 ms after any GUI tool (`hacer_clic`, `escribir_en_pantalla`, `presionar_tecla`, `desplazar_pantalla`) so Gemini immediately verifies the visual result!
      4. **Despacho de Herramientas + UI:** Runs Apolo's `REGISTRO` tools in `asyncio.to_thread`, updating the floating bubble (`ui.mostrar(...)`), chat window (`chat.enviar(...)`), and SQLite `Historial`, and sends `function_result` back to Gemini Live! Checks `FrenoEmergencia` (`Esc x2`) to cancel active work immediately.

---

### Task 6 (Wave 4 — Executor: `Gemini Neon (High)`): Integración Total en `Agente`, `SesionVoz`, CLI (`--live`), `personalidad.md` y `.env.example`

**Files:**
- Modify: `asistente/herramientas/__init__.py`
- Modify: `asistente/agente.py`
- Modify: `asistente/voz/sesion.py`
- Modify: `asistente/__main__.py`
- Modify: `personalidad.md`
- Modify: `.env.example`
- Create: `tests/test_integracion_skydive.py`

**Interfaces & Wiring:**
- `asistente/herramientas/__init__.py`: Register `pantalla` module alongside `archivos`, `sistema`, and `hyprland`.
- `asistente/agente.py`:
  - Check `MotorInstantaneo.interpretar(texto)` at the start of `Agente.turno(texto)`: if matched, execute immediately via `escritorio.accion` / `herramientas.sistema` in `< 5 ms`, record to log, and return the instant response without calling the LLM!
  - Add `al_delta: Callable[[str], None] | None = None` parameter to `Agente.turno(texto, al_delta=None)` using `self.llm.completar_stream(..., al_texto=al_delta)`.
  - Handle dict tool outputs carrying `{"texto": ..., "_imagen_jpeg": bytes}` by storing the text in the `"tool"` message and injecting the ephemeral multimodal screenshot message for the next model turn (keeping old turns lightweight so context never bloats!).
- `asistente/voz/sesion.py` & `asistente/__main__.py`:
  - Wire `ColaHabla` streaming TTS into `SesionVoz.atender(...)` so voice mode speaks the first sentence as soon as it streams from the LLM!
  - Add `--live` CLI flag to `python -m asistente --live` (and honor `VOZ_MODO=live` in `--voz` / `--servicio`), launching `SesionLive` connected to the same `Burbuja`, `Chat`, global hotkeys (`Alt+Espacio` toggles live listening/mute, `Alt+Shift+Espacio` opens chat, `Esc x2` emergency-stops GUI actions), with automatic fallback to fast streaming `SesionVoz` if `GEMINI_API_KEY` is missing!
- `personalidad.md` & `.env.example`:
  - Update `personalidad.md` so Apolo knows it runs on **both Windows and GNU/Linux**, **CAN see the screen and click/type/scroll inside any app or browser (like YouTube)** using `ver_pantalla`, `hacer_clic`, `escribir_en_pantalla`, `presionar_tecla`, `desplazar_pantalla`, acts immediately without asking permission except for `sudo` / admin installs, and keeps spoken replies ultra-concise (1 short natural sentence).
  - Document `SEGURIDAD_MODO=fluido`, `VOZ_MODO=live`, `VOZ_LIVE_MODELO=gemini-live-1`, `LIVE_VISION=1`, `VOZ_SILENCIO=0.65` in `.env.example`.
