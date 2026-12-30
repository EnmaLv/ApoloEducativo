/* =====================================================================
   Apolo Educativo — Cliente PWA accesible, chat fluido y voz en tiempo real
   Este archivo es únicamente capa visual y de interacción por audio/texto.
   Toda la lógica pedagógica y la voz neuronal viven en el servidor (/api/*).
   ===================================================================== */

(() => {
  "use strict";

  const CLAVE_TOKEN = "apolo-jwt-sesion";
  const CLAVE_FIREBASE_ID_TOKEN = "apolo-firebase-id-token";
  const CLAVE_TEMA = "apolo-tema";
  const CLAVE_FUENTE = "apolo-fuente-grande";
  const CLAVE_AUTO_VOZ = "apolo-auto-voz";
  const CLAVE_RITMO_VOZ = "apolo-ritmo-voz";

  /* Parámetros del detector automático de voz (VAD), inspirados en Apolo local */
  const VOZ_SILENCIO_MS = 850;
  const VOZ_ESPERA_MS = 7000;
  const VOZ_MAXIMO_MS = 25000;
  const VAD_CALIBRACION_MS = 160;
  const VAD_INICIO_VOZ_MS = 120;
  const VAD_INTERVALO_MS = 40;
  const REESCUCHA_PAUSA_MS = 250;
  const AUDIO_MINIMO_BYTES = 200;
  const MAX_CACHE_TTS = 40;

  const NOMBRES_AMBITO = {
    lenguaje: "Palabras y retos visuales",
    comprension: "Lectura y calma",
    ciencias_glosario: "Ciencias y naturaleza",
    organizacion: "Ordenar mis tareas",
    creatividad: "Historias y creatividad",
    salud_habitos: "Hábitos y bienestar"
  };

  const FRASES_LOGRO_CORTO = [
    "¡Genial, una estrella por tu esfuerzo!",
    "¡Muy bien, sumaste una estrella!",
    "¡Excelente, otra estrella para ti!"
  ];

  const NOMBRES_CAMPOS_ERROR = {
    titulo: "Título",
    icono: "Icono",
    ambito: "Materia",
    descripcion_corta: "Descripción corta",
    idea_docente: "Tu idea de la guía",
    pasos: "Pasos",
    nombre: "Nombre",
    mensaje: "Mensaje",
    guia_id: "Guía",
    codigo_o_pase: "Código de mochila"
  };

  const estado = {
    token: "",
    usuario: null,
    salud: null,
    guias: [],
    guiaActivaId: "",
    guiaCompartidaUrl: new URLSearchParams(window.location.search).get("guia") || "",
    paseMochilaUrl: new URLSearchParams(window.location.search).get("pase") || "",
    nombreElegido: "Explorador",
    vistaActual: "chat",
    progreso: {
      estrellas: 0,
      medallas: [],
      guia_activa: "",
      paso_actual: 1,
      total_pasos: 4,
      esperando_confirmacion: false
    },
    chatMensajes: [],
    indiceFraseLogro: 0,
    timerCelebracion: null,
    ultimaRespuesta: null,
    ocupado: false,
    autoVoz: true,
    vozLenta: false,

    /* Reproductor de voz neuronal (/api/tts) con caché y barge-in */
    audioApolo: new Audio(),
    cacheAudioTts: new Map(),
    abortTts: null,
    solicitudTtsId: 0,
    botonAudioActivo: null,

    /* Grabación de micrófono + VAD automático + conversación continua manos libres */
    grabando: false,
    modoConversacionVoz: false,
    vadDetectoVoz: false,
    contextoMic: "chat",
    mediaRecorder: null,
    streamAudio: null,
    fragmentosAudio: [],
    cancelarEnvioAudio: false,
    audioCtxVad: null,
    timerVad: null,
    timerReescucha: null,
    timerOcultarEstadoMic: null,
    reconocimientoVoz: null,

    mochilaActual: null,
    eventoInstalacionPwa: null,
    ultimoMensajeCopia: "",
    temporizadoresCopia: new WeakMap(),
    firebaseAuthInicializado: false,
    borradorGuiaIA: null
  };

  estado.audioApolo.preload = "auto";

  const el = {};

  function $(id) {
    return document.getElementById(id);
  }

  function mapearElementos() {
    [
      "anunciador-polite", "anunciador-alerta", "etiqueta-usuario",
      "resumen-logros", "contador-estrellas", "btn-ver-medallas", "btn-abrir-mochila",
      "btn-voz-cabecera", "btn-tema", "btn-fuente", "btn-modo-profe", "btn-modo-profe-pie",
      "vista-bienvenida", "banner-guia-compartida", "texto-guia-compartida",
      "input-nombre-propio",
      "btn-entrar-nino", "btn-bienvenida-google", "estado-bienvenida",
      "bloque-traer-progreso", "form-restaurar-mochila", "input-codigo-mochila",
      "btn-restaurar-mochila", "estado-restaurar-mochila",
      "vista-estudio", "btn-tab-chat", "btn-tab-mision", "btn-tab-guias", "btn-instalar-pwa",
      "banner-celebracion", "texto-celebracion", "btn-cerrar-celebracion",
      "caja-error", "texto-error", "btn-cerrar-error",
      "panel-chat", "titulo-chat", "btn-ritmo-chat", "texto-ritmo-chat", "btn-nuevo-chat",
      "chat-hilo", "chat-bienvenida", "chat-mensajes", "chat-pensando", "texto-chat-pensando",
      "chat-barra-voz", "chat-estado-microfono", "texto-chat-estado-mic",
      "btn-chat-enviar-voz", "btn-chat-cancelar-mic",
      "form-chat", "input-chat", "btn-chat-microfono", "icono-chat-mic", "btn-chat-enviar",
      "panel-mision", "icono-mision-activa", "titulo-mision-activa", "etiqueta-paso",
      "btn-cambiar-guia", "btn-reiniciar-guia",
      "barra-progreso", "lista-pasos-puntos",
      "estado-pensando", "texto-estado-pensando",
      "mensaje-apolo", "btn-escuchar-apolo", "btn-toggle-pista-guia", "texto-toggle-pista-guia",
      "btn-auto-voz", "texto-auto-voz", "btn-ritmo-voz", "texto-ritmo-voz",
      "caja-reto-visual", "texto-reto-visual",
      "bloque-opciones-rapidas", "contenedor-opciones-rapidas",
      "btn-hablar", "icono-microfono", "texto-microfono", "estado-microfono", "texto-transcripcion",
      "btn-guia-enviar-voz", "btn-guia-cancelar-mic",
      "form-respuesta-guia", "input-respuesta-guia", "btn-responder-guia",
      "panel-guias", "rejilla-guias",
      "modal-medallas", "modal-total-estrellas", "texto-resumen-estrellas",
      "texto-resumen-medallas", "lista-medallas", "btn-medallas-a-mochila",
      "modal-mochila", "mochila-resumen", "mochila-estado", "mochila-contenido",
      "mochila-codigo", "btn-copiar-codigo-mochila", "input-enlace-mochila",
      "btn-copiar-enlace-mochila", "enlace-mochila-whatsapp", "enlace-mochila-telegram",
      "btn-mochila-compartir-nativo", "mochila-bloque-google",
      "btn-vincular-google-nino", "mochila-estado-google",
      "modal-compartir", "compartir-descripcion", "input-enlace-compartir",
      "btn-copiar-enlace", "enlace-whatsapp", "enlace-telegram", "btn-compartir-nativo",
      "modal-profe", "profe-paso-auth", "profe-aviso-estudiante", "profe-texto-auth-base",
      "profe-estado-auth", "btn-google-oauth", "btn-cerrar-sesion-estudiante",
      "profe-paso-pendiente", "profe-insignia-estado", "profe-pendiente-correo",
      "profe-pendiente-titulo", "profe-pendiente-descripcion", "profe-nota-solicitud",
      "profe-estado-pendiente", "btn-comprobar-aprobacion-docente",
      "btn-reenviar-solicitud-docente", "btn-cerrar-sesion-pendiente",
      "form-crear-guia", "profe-sesion-tarjeta", "profe-sesion-info", "profe-nombre-sesion",
      "btn-cerrar-sesion",
      "guia-ambito", "guia-titulo", "guia-idea-docente",
      "profe-estado-crear", "btn-previsualizar-guia", "btn-guardar-guia",
      "vista-previa-guia", "btn-limpiar-previa", "previa-icono", "previa-titulo",
      "previa-descripcion", "previa-lista-pasos",
      "profe-panel-admin", "btn-recargar-solicitudes-admin",
      "admin-estado-solicitudes", "lista-solicitudes-docentes"
    ].forEach((id) => {
      el[id] = $(id);
    });
  }

  /* ==================== UTILIDADES ACCESIBLES ==================== */
  function escuchar(nodo, evento, manejador, opciones) {
    if (nodo && typeof nodo.addEventListener === "function") {
      nodo.addEventListener(evento, manejador, opciones);
    }
  }

  function formatearCantidad(cantidad, singular, plural) {
    const n = Number(cantidad) || 0;
    return `${n} ${n === 1 ? singular : plural}`;
  }

  function nombreLegibleAmbito(clave) {
    if (!clave) return "Guía educativa";
    return NOMBRES_AMBITO[clave] || "Guía educativa";
  }

  function anunciar(mensaje, urgente = false) {
    const nodo = urgente ? el["anunciador-alerta"] : el["anunciador-polite"];
    if (!nodo) return;
    nodo.textContent = "";
    requestAnimationFrame(() => {
      nodo.textContent = mensaje;
    });
  }

  function mostrarError(mensaje) {
    el["texto-error"].textContent = mensaje;
    el["caja-error"].hidden = false;
    anunciar(mensaje, true);
  }

  function ocultarError() {
    el["caja-error"].hidden = true;
    el["texto-error"].textContent = "";
  }

  function ocultarCelebracion() {
    if (estado.timerCelebracion) {
      clearTimeout(estado.timerCelebracion);
      estado.timerCelebracion = null;
    }
    el["banner-celebracion"].hidden = true;
  }

  function mostrarAvisoAlegre(texto, duracionMs = 4200) {
    if (!texto) return;
    if (estado.timerCelebracion) {
      clearTimeout(estado.timerCelebracion);
      estado.timerCelebracion = null;
    }

    el["texto-celebracion"].textContent = texto;
    el["banner-celebracion"].hidden = false;
    anunciar(texto);

    estado.timerCelebracion = setTimeout(() => {
      el["banner-celebracion"].hidden = true;
      estado.timerCelebracion = null;
    }, duracionMs);
  }

  function mostrarCelebracionCorta(respuesta) {
    if (!respuesta || !respuesta.gana_estrella) return;
    const tieneMedalla = Array.isArray(respuesta.medallas_nuevas) && respuesta.medallas_nuevas.length > 0;
    let texto = "";
    if (tieneMedalla) {
      texto = "¡Genial, una estrella y nueva medalla!";
    } else {
      texto = FRASES_LOGRO_CORTO[estado.indiceFraseLogro % FRASES_LOGRO_CORTO.length];
      estado.indiceFraseLogro += 1;
    }
    mostrarAvisoAlegre(texto, 3500);
  }

  function guardarStorage(clave, valor) {
    try {
      if (valor === null || valor === undefined || valor === "") {
        sessionStorage.removeItem(clave);
      } else {
        sessionStorage.setItem(clave, valor);
      }
    } catch (_) {}
  }

  function leerStorage(clave) {
    try {
      return sessionStorage.getItem(clave) || "";
    } catch (_) {
      return "";
    }
  }

  function guardarPref(clave, valor) {
    try {
      if (valor === null) {
        localStorage.removeItem(clave);
      } else {
        localStorage.setItem(clave, valor);
      }
    } catch (_) {}
  }

  function leerPref(clave) {
    try {
      return localStorage.getItem(clave);
    } catch (_) {
      return null;
    }
  }

  function construirUrlGuia(guiaId) {
    const base = (estado.salud && estado.salud.public_app_url)
      ? estado.salud.public_app_url.replace(/\/+$/, "")
      : window.location.origin;
    return `${base}/?guia=${encodeURIComponent(guiaId)}`;
  }

  function mostrarEstadoSuave(nodo, texto, esError = false) {
    if (!nodo) return;
    nodo.textContent = texto || "";
    nodo.classList.toggle("es-error", Boolean(esError && texto));
  }

  function esPistaUtil(texto) {
    const limpio = String(texto || "").trim();
    if (limpio.length < 10) return false;
    if (/^(¡?t[uú] puedes!?|muy bien|sigue as[ií]|escucha con calma|intenta de nuevo|excelente|genial)\.?$/i.test(limpio)) {
      return false;
    }
    return true;
  }

  function actualizarEstadoPensando(activo, texto = "Apolo está escribiendo…", modo = "guia") {
    estado.ocupado = activo;

    if (modo === "chat") {
      el["chat-pensando"].hidden = !activo;
      el["texto-chat-pensando"].textContent = texto;
      if (activo) {
        desplazarChatAlFinal();
      }
    } else {
      el["estado-pensando"].hidden = !activo;
      el["texto-estado-pensando"].textContent = texto;
    }

    el["btn-hablar"].disabled = activo && !(estado.grabando && estado.contextoMic === "guia");
    el["btn-chat-microfono"].disabled = activo && !(estado.grabando && estado.contextoMic === "chat");
    el["btn-chat-enviar"].disabled = activo;
    el["btn-reiniciar-guia"].disabled = activo;
    el["btn-cambiar-guia"].disabled = activo;
    if (el["input-respuesta-guia"]) el["input-respuesta-guia"].disabled = activo;
    if (el["btn-responder-guia"]) el["btn-responder-guia"].disabled = activo;
    document.querySelectorAll(".btn-opcion-rapida, .chip-inicio-chat").forEach((btn) => {
      btn.disabled = activo;
    });

    if (activo) {
      anunciar(texto);
    }
  }

  /* ==================== TEMA INSTANTÁNEO Y FUENTE GRANDE ==================== */
  function aplicarTema(tema) {
    const limpio = tema === "oscuro" ? "oscuro" : "claro";
    document.documentElement.dataset.tema = limpio;

    const metaEsquema = document.querySelector('meta[name="color-scheme"]');
    if (metaEsquema) {
      metaEsquema.content = limpio === "oscuro" ? "dark" : "light";
    }
    const metaTema = document.querySelector('meta[name="theme-color"]');
    if (metaTema) {
      metaTema.content = limpio === "oscuro" ? "#131722" : "#F7F6F2";
    }
    if (el["btn-tema"]) {
      el["btn-tema"].setAttribute("aria-pressed", String(limpio === "oscuro"));
      el["btn-tema"].setAttribute("aria-label", limpio === "oscuro" ? "Cambiar a modo día" : "Cambiar a modo noche");
    }
  }

  function alternarTema() {
    const actual = document.documentElement.dataset.tema === "oscuro" ? "oscuro" : "claro";
    const siguiente = actual === "oscuro" ? "claro" : "oscuro";
    aplicarTema(siguiente);
    guardarPref(CLAVE_TEMA, siguiente);
    anunciar(siguiente === "oscuro" ? "Modo noche suave activado" : "Modo día activado");
  }

  function aplicarFuenteGrande(activa) {
    document.documentElement.classList.toggle("fuente-grande", activa);
    el["btn-fuente"].setAttribute("aria-pressed", String(activa));
  }

  function alternarFuenteGrande() {
    const activa = !document.documentElement.classList.contains("fuente-grande");
    aplicarFuenteGrande(activa);
    guardarPref(CLAVE_FUENTE, activa ? "1" : null);
    anunciar(activa ? "Letra grande activada" : "Tamaño de letra normal");
  }

  /* ==================== VOZ HUMANA REAL DE APOLO (POST /api/tts + caché + barge-in) ==================== */
  function limpiarBotonAudioActivo() {
    if (estado.botonAudioActivo) {
      estado.botonAudioActivo.classList.remove("reproduciendo");
      estado.botonAudioActivo = null;
    }
  }

  function detenerAudioApolo() {
    estado.solicitudTtsId += 1;

    if (estado.abortTts) {
      try { estado.abortTts.abort(); } catch (_) {}
      estado.abortTts = null;
    }

    try {
      estado.audioApolo.pause();
      estado.audioApolo.currentTime = 0;
      estado.audioApolo.onended = null;
      estado.audioApolo.onerror = null;
    } catch (_) {}

    if ("speechSynthesis" in window) {
      try { window.speechSynthesis.cancel(); } catch (_) {}
    }

    limpiarBotonAudioActivo();
  }

  function guardarCacheTts(clave, blobUrl) {
    if (estado.cacheAudioTts.has(clave)) {
      const previo = estado.cacheAudioTts.get(clave);
      if (previo !== blobUrl) {
        try { URL.revokeObjectURL(previo); } catch (_) {}
      }
      estado.cacheAudioTts.delete(clave);
    }
    estado.cacheAudioTts.set(clave, blobUrl);

    if (estado.cacheAudioTts.size > MAX_CACHE_TTS) {
      const primeraClave = estado.cacheAudioTts.keys().next().value;
      const primeraUrl = estado.cacheAudioTts.get(primeraClave);
      estado.cacheAudioTts.delete(primeraClave);
      try { URL.revokeObjectURL(primeraUrl); } catch (_) {}
    }
  }

  function elegirVozNaturalRespaldo() {
    if (!("speechSynthesis" in window)) return null;
    const voces = window.speechSynthesis.getVoices() || [];
    const esEspanol = (v) => v.lang && v.lang.toLowerCase().startsWith("es");
    const esNatural = (v) => /natural|online|neural|camila|paola|dalia|paloma|elena/i.test(v.name || "");

    return (
      voces.find((v) => esEspanol(v) && esNatural(v) && v.lang.toLowerCase().startsWith("es-pe")) ||
      voces.find((v) => esEspanol(v) && esNatural(v) && v.lang.toLowerCase().startsWith("es-ve")) ||
      voces.find((v) => esEspanol(v) && esNatural(v)) ||
      voces.find((v) => v.lang && v.lang.toLowerCase().startsWith("es-pe")) ||
      voces.find((v) => v.lang && v.lang.toLowerCase().startsWith("es-ve")) ||
      voces.find((v) => v.lang && v.lang.toLowerCase().startsWith("es-mx")) ||
      voces.find((v) => v.lang && v.lang.toLowerCase().startsWith("es-es")) ||
      voces.find((v) => esEspanol(v)) ||
      null
    );
  }

  function hablarConNavegador(texto, miId, { autoReescuchar = false, contextoReescucha = null } = {}) {
    if (!("speechSynthesis" in window) || miId !== estado.solicitudTtsId) {
      limpiarBotonAudioActivo();
      return;
    }
    try {
      window.speechSynthesis.cancel();
      const locucion = new SpeechSynthesisUtterance(texto);
      locucion.lang = "es-PE";
      locucion.rate = estado.vozLenta ? 0.92 : 1.12;
      locucion.pitch = 1.0;
      const voz = elegirVozNaturalRespaldo();
      if (voz) {
        locucion.voice = voz;
        locucion.lang = voz.lang;
      }
      locucion.onend = () => {
        if (miId === estado.solicitudTtsId) {
          limpiarBotonAudioActivo();
          if (autoReescuchar && contextoReescucha) {
            programarReescuchaContinua(contextoReescucha);
          }
        }
      };
      locucion.onerror = () => {
        if (miId === estado.solicitudTtsId) {
          limpiarBotonAudioActivo();
          if (autoReescuchar && contextoReescucha) {
            programarReescuchaContinua(contextoReescucha);
          }
        }
      };
      window.speechSynthesis.speak(locucion);
    } catch (_) {
      limpiarBotonAudioActivo();
      if (autoReescuchar && contextoReescucha) {
        programarReescuchaContinua(contextoReescucha);
      }
    }
  }

  function reproducirBlobUrl(url, miId, { autoReescuchar = false, contextoReescucha = null } = {}) {
    if (miId !== estado.solicitudTtsId) return;
    try {
      const velocidad = estado.vozLenta ? 0.92 : 1.06;
      estado.audioApolo.src = url;
      estado.audioApolo.defaultPlaybackRate = velocidad;
      estado.audioApolo.playbackRate = velocidad;
      estado.audioApolo.currentTime = 0;
      estado.audioApolo.onended = () => {
        if (miId === estado.solicitudTtsId) {
          limpiarBotonAudioActivo();
          if (autoReescuchar && contextoReescucha) {
            programarReescuchaContinua(contextoReescucha);
          }
        }
      };
      estado.audioApolo.onerror = () => {
        if (miId === estado.solicitudTtsId) {
          limpiarBotonAudioActivo();
          if (autoReescuchar && contextoReescucha) {
            programarReescuchaContinua(contextoReescucha);
          }
        }
      };
      const promesa = estado.audioApolo.play();
      if (promesa && typeof promesa.catch === "function") {
        promesa.catch(() => {
          if (miId === estado.solicitudTtsId) {
            limpiarBotonAudioActivo();
            if (autoReescuchar && contextoReescucha) {
              programarReescuchaContinua(contextoReescucha);
            }
          }
        });
      }
    } catch (_) {
      limpiarBotonAudioActivo();
      if (autoReescuchar && contextoReescucha) {
        programarReescuchaContinua(contextoReescucha);
      }
    }
  }

  async function hablar(texto, botonOrigen = null, opciones = {}) {
    const limpio = String(texto || "").trim();
    if (!limpio) return;

    detenerAudioApolo();
    const miId = estado.solicitudTtsId;

    if (botonOrigen) {
      botonOrigen.classList.add("reproduciendo");
      estado.botonAudioActivo = botonOrigen;
    }

    const ritmo = estado.vozLenta ? "lento" : "normal";
    const claveCache = `${ritmo}::${limpio}`;
    if (estado.cacheAudioTts.has(claveCache)) {
      reproducirBlobUrl(estado.cacheAudioTts.get(claveCache), miId, opciones);
      return;
    }

    const controller = new AbortController();
    estado.abortTts = controller;

    try {
      const headers = new Headers({ "Content-Type": "application/json" });
      if (estado.token) {
        headers.set("Authorization", `Bearer ${estado.token}`);
      }

      const resp = await fetch("/api/tts", {
        method: "POST",
        headers,
        body: JSON.stringify({ texto: limpio, ritmo }),
        signal: controller.signal,
        credentials: "same-origin"
      });

      if (miId !== estado.solicitudTtsId) return;
      estado.abortTts = null;

      if (!resp.ok) {
        throw new Error("TTS no disponible");
      }

      const tipo = resp.headers.get("content-type") || "";
      if (!tipo.includes("audio")) {
        throw new Error("Respuesta de audio inválida");
      }

      const blob = await resp.blob();
      if (miId !== estado.solicitudTtsId) return;
      if (!blob || blob.size === 0) {
        throw new Error("Audio vacío");
      }

      const blobUrl = URL.createObjectURL(blob);
      guardarCacheTts(claveCache, blobUrl);
      reproducirBlobUrl(blobUrl, miId, opciones);
    } catch (error) {
      if (error && error.name === "AbortError") {
        return;
      }
      if (miId !== estado.solicitudTtsId) return;
      estado.abortTts = null;
      hablarConNavegador(limpio, miId, opciones);
    }
  }

  function aplicarEstadoAutoVoz(activa) {
    estado.autoVoz = activa;
    if (el["btn-auto-voz"]) {
      el["btn-auto-voz"].setAttribute("aria-pressed", String(activa));
    }
    if (el["texto-auto-voz"]) {
      el["texto-auto-voz"].textContent = activa ? "Voz automática: Sí" : "Voz automática: No";
    }
    if (el["btn-voz-cabecera"]) {
      el["btn-voz-cabecera"].setAttribute("aria-pressed", String(activa));
    }
  }

  function alternarAutoVoz() {
    const nuevo = !estado.autoVoz;
    aplicarEstadoAutoVoz(nuevo);
    guardarPref(CLAVE_AUTO_VOZ, nuevo ? "1" : "0");
    if (!nuevo) {
      detenerAudioApolo();
    }
    anunciar(nuevo ? "Voz automática activada" : "Voz automática desactivada");
  }

  function aplicarRitmoVoz(lenta) {
    estado.vozLenta = lenta;
    const etiqueta = lenta ? "Ritmo: Lento" : "Ritmo: Normal";
    if (el["btn-ritmo-voz"]) {
      el["btn-ritmo-voz"].setAttribute("aria-pressed", String(lenta));
    }
    if (el["texto-ritmo-voz"]) {
      el["texto-ritmo-voz"].textContent = etiqueta;
    }
    if (el["btn-ritmo-chat"]) {
      el["btn-ritmo-chat"].setAttribute("aria-pressed", String(lenta));
    }
    if (el["texto-ritmo-chat"]) {
      el["texto-ritmo-chat"].textContent = etiqueta;
    }
    try {
      const velocidad = lenta ? 0.92 : 1.06;
      estado.audioApolo.defaultPlaybackRate = velocidad;
      estado.audioApolo.playbackRate = velocidad;
    } catch (_) {}
  }

  function alternarRitmoVoz() {
    const lenta = !estado.vozLenta;
    aplicarRitmoVoz(lenta);
    guardarPref(CLAVE_RITMO_VOZ, lenta ? "lento" : "normal");
    anunciar(lenta ? "Ritmo de voz lento activado" : "Ritmo de voz normal activado");
  }

  /* ==================== CLIENTE HTTP HACIA /api/* ==================== */
  function traducirMensajeValidacion(msg) {
    let texto = String(msg || "").trim();
    texto = texto.replace(/^Value error,\s*/i, "");
    if (/^Field required$/i.test(texto)) {
      return "falta completar este campo obligatorio";
    }
    const minChars = texto.match(/String should have at least (\d+) characters?/i);
    if (minChars) {
      return `debe tener al menos ${minChars[1]} caracteres`;
    }
    const maxChars = texto.match(/String should have at most (\d+) characters?/i);
    if (maxChars) {
      return `debe tener máximo ${maxChars[1]} caracteres`;
    }
    const minItems = texto.match(/List should have at least (\d+) items?/i);
    if (minItems) {
      return `debe incluir al menos ${minItems[1]} elementos`;
    }
    const maxItems = texto.match(/List should have at most (\d+) items?/i);
    if (maxItems) {
      return `debe incluir máximo ${maxItems[1]} elementos`;
    }
    if (/Input should be a valid/i.test(texto)) {
      return "revisa que el valor tenga un formato válido";
    }
    return texto;
  }

  function nombreLegibleCampo(loc) {
    if (!Array.isArray(loc) || loc.length === 0) return "";
    const clave = String(loc[loc.length - 1] || "");
    if (NOMBRES_CAMPOS_ERROR[clave]) return NOMBRES_CAMPOS_ERROR[clave];
    const padre = loc.length > 1 ? String(loc[loc.length - 2] || "") : "";
    if (NOMBRES_CAMPOS_ERROR[padre]) return NOMBRES_CAMPOS_ERROR[padre];
    return "";
  }

  function formatearDetalleError(datos) {
    const respaldo = "No pude conectar con Apolo en este momento. Inténtalo de nuevo.";
    if (!datos) return respaldo;
    const raw = datos.error !== undefined
      ? datos.error
      : (datos.mensaje !== undefined ? datos.mensaje : datos.detail);
    if (raw === undefined || raw === null || raw === "") return respaldo;

    if (typeof raw === "string") {
      return raw.trim() || respaldo;
    }

    if (Array.isArray(raw)) {
      const partes = raw
        .map((item) => {
          if (typeof item === "string") return item.trim();
          if (item && typeof item === "object") {
            const campo = nombreLegibleCampo(item.loc);
            const msgBase = item.msg || item.mensaje || item.message || "";
            const msg = msgBase ? traducirMensajeValidacion(msgBase) : "";
            if (campo && msg) return `${campo}: ${msg}`;
            if (msg) return msg;
            if (item.error) return String(item.error);
            try {
              return JSON.stringify(item);
            } catch (_) {
              return "";
            }
          }
          return "";
        })
        .filter(Boolean);
      return partes.length > 0 ? partes.join(". ") : respaldo;
    }

    if (typeof raw === "object") {
      const directo = raw.mensaje || raw.message || raw.error || raw.msg;
      if (typeof directo === "string" && directo.trim()) {
        return directo.trim();
      }
      try {
        return JSON.stringify(raw);
      } catch (_) {
        return respaldo;
      }
    }

    return String(raw);
  }

  async function apiFetch(ruta, opciones = {}) {
    const headers = new Headers(opciones.headers || {});
    if (estado.token) {
      headers.set("Authorization", `Bearer ${estado.token}`);
    }
    if (opciones.body && !(opciones.body instanceof FormData) && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }

    const respuesta = await fetch(ruta, {
      ...opciones,
      headers,
      credentials: "same-origin"
    });

    let datos = null;
    const tipo = respuesta.headers.get("content-type") || "";
    if (tipo.includes("application/json")) {
      datos = await respuesta.json();
    }

    if (!respuesta.ok) {
      const error = new Error(formatearDetalleError(datos));
      error.status = respuesta.status;
      throw error;
    }

    return datos;
  }

  /* ==================== RENDERIZADO SEGURO (SOLO DOM API) ==================== */
  function limpiarHijos(nodo) {
    while (nodo.firstChild) {
      nodo.removeChild(nodo.firstChild);
    }
  }

  function obtenerGuiaPorId(guiaId) {
    return estado.guias.find((g) => g.id === guiaId) || null;
  }

  function obtenerPasoObjeto(guia, numeroPaso) {
    if (!guia || !Array.isArray(guia.pasos)) return null;
    const indice = Math.max(0, (Number(numeroPaso) || 1) - 1);
    return guia.pasos[indice] || null;
  }

  function esDocenteGoogle(usuario = estado.usuario) {
    return Boolean(estado.token && usuario && usuario.rol === "docente");
  }

  function esSesionGoogleOAuth(usuario = estado.usuario) {
    return Boolean(usuario && (usuario.metodo_auth === "firebase_oauth2" || usuario.rol === "docente"));
  }

  function estadoDocenteActual(usuario = estado.usuario) {
    return String((usuario && usuario.estado_docente) || "").trim().toLowerCase();
  }

  function esDocenteAdmin(usuario = estado.usuario) {
    return Boolean(esDocenteGoogle(usuario) && usuario && usuario.es_admin);
  }

  function actualizarPanelSesionProfe() {
    if (!el["profe-paso-auth"] || !el["form-crear-guia"]) return;

    const tieneSesion = Boolean(estado.token && estado.usuario);
    const esDocente = esDocenteGoogle(estado.usuario);
    const esGoogleNoDocente = Boolean(tieneSesion && estado.usuario.metodo_auth === "firebase_oauth2" && !esDocente);
    const esAdmin = esDocenteAdmin(estado.usuario);

    el["profe-paso-auth"].hidden = esDocente || esGoogleNoDocente;
    if (el["profe-paso-pendiente"]) {
      el["profe-paso-pendiente"].hidden = !esGoogleNoDocente;
    }
    el["form-crear-guia"].hidden = !esDocente;
    if (el["profe-panel-admin"]) {
      el["profe-panel-admin"].hidden = !esAdmin;
    }

    if (esGoogleNoDocente) {
      const usuario = estado.usuario;
      const correo = String(usuario.email || usuario.correo || "").trim();
      const estadoDoc = estadoDocenteActual(usuario);

      if (el["profe-pendiente-correo"]) {
        el["profe-pendiente-correo"].textContent = correo ? `Cuenta Google: ${correo}` : "Cuenta Google verificada";
      }

      if (el["profe-insignia-estado"]) {
        el["profe-insignia-estado"].classList.remove("es-pendiente", "es-rechazado", "es-aprobado");
        if (estadoDoc === "rechazado") {
          el["profe-insignia-estado"].classList.add("es-rechazado");
          el["profe-insignia-estado"].textContent = "❌ Solicitud no aprobada";
        } else if (estadoDoc === "pendiente") {
          el["profe-insignia-estado"].classList.add("es-pendiente");
          el["profe-insignia-estado"].textContent = "⏳ Solicitud enviada · Pendiente de aprobación";
        } else {
          el["profe-insignia-estado"].classList.add("es-pendiente");
          el["profe-insignia-estado"].textContent = "🎓 Acceso docente por solicitud";
        }
      }

      if (el["profe-pendiente-titulo"]) {
        if (estadoDoc === "rechazado") {
          el["profe-pendiente-titulo"].textContent = "Tu solicitud docente no fue aprobada";
        } else if (estadoDoc === "pendiente") {
          el["profe-pendiente-titulo"].textContent = "Tu acceso docente está en revisión";
        } else {
          el["profe-pendiente-titulo"].textContent = "¿Eres docente? Solicita tu acceso";
        }
      }

      if (el["profe-pendiente-descripcion"]) {
        if (estadoDoc === "rechazado") {
          el["profe-pendiente-descripcion"].textContent =
            "Por ahora tu cuenta no tiene permisos para crear guías. Puedes seguir usando Apolo normalmente como estudiante o enviar una nota nueva si eres docente.";
        } else if (estadoDoc === "pendiente") {
          el["profe-pendiente-descripcion"].textContent =
            "Enviamos tu solicitud al creador de Apolo Educativo para confirmar que eres docente. Mientras tanto, puedes usar Apolo normalmente como estudiante.";
        } else {
          el["profe-pendiente-descripcion"].textContent =
            "Tu cuenta de Google está vinculada en modo estudiante. Si eres docente, agrega una nota opcional y envía tu solicitud al creador de Apolo Educativo.";
        }
      }
      return;
    }

    if (!esDocente) {
      if (el["profe-aviso-estudiante"]) {
        limpiarHijos(el["profe-aviso-estudiante"]);
        if (tieneSesion) {
          const nombreEstudiante = String(estado.usuario.nombre || "Explorador").trim();
          el["profe-aviso-estudiante"].appendChild(document.createTextNode("Ahora estás en modo estudiante ("));
          const strong = document.createElement("strong");
          strong.textContent = nombreEstudiante;
          el["profe-aviso-estudiante"].appendChild(strong);
          el["profe-aviso-estudiante"].appendChild(
            document.createTextNode("). Los estudiantes aprenden libremente sin registro. Para crear guías como docente, verifica tu cuenta con Google (OAuth 2.0) y solicita aprobación al creador de Apolo.")
          );
          el["profe-aviso-estudiante"].hidden = false;
        } else {
          el["profe-aviso-estudiante"].hidden = true;
        }
      }
      if (el["profe-texto-auth-base"]) {
        el["profe-texto-auth-base"].hidden = tieneSesion;
      }
      if (el["btn-cerrar-sesion-estudiante"]) {
        el["btn-cerrar-sesion-estudiante"].hidden = !tieneSesion;
      }
      return;
    }

    const usuario = estado.usuario;
    const nombre = String(usuario.nombre || "").trim();
    const correo = String(usuario.email || usuario.correo || "").trim();
    const identidad = (nombre && correo && nombre.toLowerCase() !== correo.toLowerCase())
      ? `${nombre} · ${correo}`
      : (correo || nombre || "Docente");

    if (el["profe-sesion-tarjeta"]) {
      el["profe-sesion-tarjeta"].classList.remove("es-invitado");
    }
    if (el["profe-nombre-sesion"]) {
      el["profe-nombre-sesion"].textContent = esAdmin
        ? `🛡️ Creador / Admin verificado (Google OAuth 2.0): ${identidad}`
        : `🔐 Docente verificado (Google OAuth 2.0): ${identidad}`;
    }
  }

  function actualizarCabeceraUsuario() {
    if (estado.usuario) {
      const nombre = estado.usuario.nombre || "Explorador";
      const esPendiente = estado.usuario.metodo_auth === "firebase_oauth2"
        && estado.usuario.rol !== "docente"
        && estadoDocenteActual(estado.usuario) === "pendiente";
      const esOAuth = esSesionGoogleOAuth(estado.usuario);
      if (esPendiente) {
        el["etiqueta-usuario"].textContent = `⏳ ${nombre}`;
      } else {
        el["etiqueta-usuario"].textContent = esOAuth ? `🔐 ${nombre}` : `Hola, ${nombre}`;
      }
      el["resumen-logros"].hidden = false;
    } else {
      el["etiqueta-usuario"].textContent = "Paso a paso";
      el["resumen-logros"].hidden = true;
    }
    actualizarPanelSesionProfe();
  }

  function actualizarLogros(progreso) {
    if (!progreso) return;
    estado.progreso = { ...estado.progreso, ...progreso };
    const estrellas = Number(estado.progreso.estrellas || 0);
    const medallas = Array.isArray(estado.progreso.medallas) ? estado.progreso.medallas : [];

    el["contador-estrellas"].textContent = String(estrellas);
    el["btn-ver-medallas"].setAttribute(
      "aria-label",
      `${formatearCantidad(estrellas, "estrella", "estrellas")} y ${formatearCantidad(medallas.length, "medalla", "medallas")}. Ver logros`
    );

    el["modal-total-estrellas"].textContent = String(estrellas);
    el["texto-resumen-estrellas"].textContent = estrellas === 1 ? "estrella conseguida" : "estrellas conseguidas";
    el["texto-resumen-medallas"].textContent = `${formatearCantidad(medallas.length, "medalla", "medallas")} ${medallas.length === 1 ? "desbloqueada" : "desbloqueadas"}`;

    limpiarHijos(el["lista-medallas"]);
    if (medallas.length === 0) {
      const li = document.createElement("li");
      li.className = "item-medalla";
      li.textContent = "🌱 Tu primera medalla aparecerá al completar un paso con Apolo.";
      el["lista-medallas"].appendChild(li);
    } else {
      medallas.forEach((medalla) => {
        const li = document.createElement("li");
        li.className = "item-medalla";
        li.textContent = typeof medalla === "string"
          ? medalla
          : `${medalla.icono || "🏅"} ${medalla.titulo || medalla.nombre || "Medalla"}`;
        el["lista-medallas"].appendChild(li);
      });
    }
  }

  /* ==================== RENDER DEL CHAT CONVERSACIONAL ==================== */
  function desplazarChatAlFinal() {
    requestAnimationFrame(() => {
      if (el["chat-hilo"]) {
        el["chat-hilo"].scrollTop = el["chat-hilo"].scrollHeight;
      }
    });
  }

  function autoAjustarInputChat() {
    const input = el["input-chat"];
    if (!input) return;
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight, 136)}px`;
  }

  function crearNodoMensajeChat(msg) {
    const fila = document.createElement("div");
    fila.className = `chat-msg ${msg.rol === "usuario" ? "usuario" : "apolo"}`;

    if (msg.rol !== "usuario") {
      const avatar = document.createElement("img");
      avatar.src = "/iconos/apolo.svg";
      avatar.alt = "";
      avatar.width = 30;
      avatar.height = 30;
      avatar.className = "chat-msg-avatar";
      fila.appendChild(avatar);
    }

    const contenido = document.createElement("div");
    contenido.className = "chat-msg-contenido";

    const burbuja = document.createElement("p");
    burbuja.className = "chat-burbuja";
    burbuja.textContent = msg.texto;
    contenido.appendChild(burbuja);

    if (msg.rol !== "usuario") {
      const textoPistaCrudo = String(msg.reto_visual || "").trim();
      const tienePistaUtil = esPistaUtil(textoPistaCrudo);
      let cajaPista = null;

      if (tienePistaUtil) {
        cajaPista = document.createElement("div");
        cajaPista.className = "chat-pista-visual";
        cajaPista.hidden = !msg.pistaAbierta;

        const etiqueta = document.createElement("p");
        etiqueta.className = "chat-pista-etiqueta";
        etiqueta.textContent = "Pista visual";

        const cuerpoPista = document.createElement("p");
        cuerpoPista.className = "chat-pista-texto";
        cuerpoPista.textContent = textoPistaCrudo;

        cajaPista.appendChild(etiqueta);
        cajaPista.appendChild(cuerpoPista);
        contenido.appendChild(cajaPista);
      }

      const acciones = document.createElement("div");
      acciones.className = "chat-msg-acciones";

      const btnEscuchar = document.createElement("button");
      btnEscuchar.type = "button";
      btnEscuchar.className = "btn-chat-util";
      btnEscuchar.textContent = "🔊 Escuchar";
      btnEscuchar.setAttribute("aria-label", "Escuchar este mensaje de Apolo");
      btnEscuchar.addEventListener("click", () => {
        hablar(msg.texto_voz || msg.texto, btnEscuchar);
      });
      acciones.appendChild(btnEscuchar);

      if (tienePistaUtil && cajaPista) {
        const btnPista = document.createElement("button");
        btnPista.type = "button";
        btnPista.className = "btn-chat-util";
        btnPista.setAttribute("aria-expanded", String(Boolean(msg.pistaAbierta)));
        btnPista.textContent = msg.pistaAbierta ? "Ocultar pista" : "💡 Ver pista";
        btnPista.addEventListener("click", () => {
          msg.pistaAbierta = !msg.pistaAbierta;
          cajaPista.hidden = !msg.pistaAbierta;
          btnPista.setAttribute("aria-expanded", String(msg.pistaAbierta));
          btnPista.textContent = msg.pistaAbierta ? "Ocultar pista" : "💡 Ver pista";
          if (msg.pistaAbierta) {
            desplazarChatAlFinal();
          }
        });
        acciones.appendChild(btnPista);
      }

      contenido.appendChild(acciones);
    }

    fila.appendChild(contenido);
    return fila;
  }

  function renderizarHiloChat() {
    const contenedor = el["chat-mensajes"];
    limpiarHijos(contenedor);

    const hayMensajes = estado.chatMensajes.length > 0;
    el["chat-bienvenida"].hidden = hayMensajes;

    if (!hayMensajes) return;

    estado.chatMensajes.forEach((msg) => {
      contenedor.appendChild(crearNodoMensajeChat(msg));
    });
    desplazarChatAlFinal();
  }

  /* ==================== RENDER DE GUÍA PASO A PASO ==================== */
  function renderizarPuntosProgreso(pasoActual, totalPasos) {
    const total = Math.max(1, Number(totalPasos) || 4);
    const actual = Math.min(total, Math.max(1, Number(pasoActual) || 1));

    el["etiqueta-paso"].textContent = `Paso ${actual} de ${total}`;
    el["barra-progreso"].max = total;
    el["barra-progreso"].value = actual;
    el["barra-progreso"].textContent = `Paso ${actual} de ${total}`;

    limpiarHijos(el["lista-pasos-puntos"]);
    for (let i = 1; i <= total; i += 1) {
      const li = document.createElement("li");
      li.className = "progreso-segmento";
      if (i < actual) {
        li.classList.add("completado");
      } else if (i === actual) {
        li.classList.add("activo");
      }
      el["lista-pasos-puntos"].appendChild(li);
    }
  }

  function esOpcionSaltar(opcion) {
    if (typeof opcion === "object" && opcion !== null) {
      if (opcion.id === "confirmar_paso" || opcion.id === "saltar_paso") return true;
    }
    const etiqueta = typeof opcion === "string"
      ? opcion
      : String((opcion && (opcion.texto || opcion.label)) || "");
    return /^(ya hice|ya lo hice|ya me s[eé]|saltar|omitir|siguiente paso|siguiente\b)/i.test(etiqueta.trim());
  }

  function esOpcionPista(opcion) {
    if (typeof opcion === "object" && opcion !== null) {
      if (opcion.id === "pedir_pista") return true;
    }
    const etiqueta = typeof opcion === "string"
      ? opcion
      : String((opcion && (opcion.texto || opcion.label)) || "");
    return /(necesito una pista|dame otra pista|dame una pista|ver pista|pedir pista|\bpista\b)/i.test(etiqueta.trim());
  }

  function renderizarOpcionesRapidas(guia, pasoActual, respuesta = null) {
    const pasoObj = obtenerPasoObjeto(guia, pasoActual);
    const opcionesPaso = (pasoObj && typeof pasoObj === "object" && Array.isArray(pasoObj.opciones_rapidas))
      ? pasoObj.opciones_rapidas
      : [];
    const opcionesRespuesta = (respuesta && Array.isArray(respuesta.opciones_rapidas))
      ? respuesta.opciones_rapidas
      : [];
    const opcionesBrutas = opcionesPaso.length > 0 ? opcionesPaso : opcionesRespuesta;
    const opciones = opcionesBrutas.filter((op) => {
      const etiqueta = typeof op === "string" ? op : String((op && (op.texto || op.label)) || "").trim();
      return Boolean(etiqueta) && !esOpcionSaltar(op);
    });

    limpiarHijos(el["contenedor-opciones-rapidas"]);
    if (opciones.length === 0) {
      el["bloque-opciones-rapidas"].hidden = true;
    } else {
      el["bloque-opciones-rapidas"].hidden = false;
      opciones.forEach((opcion) => {
        const etiqueta = typeof opcion === "string" ? opcion : (opcion.texto || opcion.label || "");
        const icono = (typeof opcion === "object" && opcion.icono) ? `${opcion.icono} ` : "";
        const esPista = esOpcionPista(opcion);

        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "btn-opcion-rapida";
        chip.disabled = estado.ocupado;
        chip.textContent = `${icono}${etiqueta}`;
        chip.addEventListener("click", () => {
          enviarMensajeChat({
            mensaje: etiqueta,
            accion_boton: esPista ? "pedir_pista" : "opcion_rapida",
            modo: "guia"
          });
        });
        el["contenedor-opciones-rapidas"].appendChild(chip);
      });
    }

    const hayRespuestaOpcion = opciones.some((op) => !esOpcionPista(op));
    if (el["form-respuesta-guia"]) {
      el["form-respuesta-guia"].hidden = hayRespuestaOpcion;
    }
  }

  function reiniciarPistaGuiaOculta(textoPista) {
    el["caja-reto-visual"].hidden = true;
    el["btn-toggle-pista-guia"].setAttribute("aria-expanded", "false");
    el["texto-toggle-pista-guia"].textContent = "Ver pista visual";

    if (textoPista) {
      el["texto-reto-visual"].textContent = textoPista;
      el["btn-toggle-pista-guia"].hidden = false;
    } else {
      el["texto-reto-visual"].textContent = "";
      el["btn-toggle-pista-guia"].hidden = true;
    }
  }

  function renderizarRespuestaGuia(respuesta, leerAutomaticamente = true, { autoReescuchar = false } = {}) {
    if (!respuesta) return;
    estado.ultimaRespuesta = respuesta;

    if (respuesta.guia_id) {
      estado.guiaActivaId = respuesta.guia_id;
    }

    const guia = obtenerGuiaPorId(estado.guiaActivaId);
    if (guia) {
      el["icono-mision-activa"].textContent = guia.icono || "🌟";
      el["titulo-mision-activa"].textContent = guia.titulo || "Tu misión con Apolo";
    }

    const pasoActual = respuesta.paso_actual || estado.progreso.paso_actual || 1;
    const totalPasos = respuesta.total_pasos || estado.progreso.total_pasos || (guia && guia.pasos ? guia.pasos.length : 4);
    renderizarPuntosProgreso(pasoActual, totalPasos);

    const textoCorto = String(respuesta.mensaje_corto || "Estoy aquí para ayudarte paso a paso.").trim();
    el["mensaje-apolo"].textContent = textoCorto;

    /* Pista visual SIEMPRE oculta por defecto; solo se muestra bajo demanda */
    reiniciarPistaGuiaOculta(String(respuesta.reto_visual || "").trim());

    renderizarOpcionesRapidas(guia, pasoActual, respuesta);

    mostrarCelebracionCorta(respuesta);

    if (leerAutomaticamente && estado.autoVoz) {
      hablar(respuesta.texto_voz || textoCorto, el["btn-escuchar-apolo"], {
        autoReescuchar,
        contextoReescucha: autoReescuchar ? "guia" : null
      });
    }
  }

  function renderizarGuias() {
    limpiarHijos(el["rejilla-guias"]);
    if (!Array.isArray(estado.guias) || estado.guias.length === 0) {
      const vacio = document.createElement("p");
      vacio.className = "texto-ayuda";
      vacio.textContent = "No hay guías disponibles en este momento.";
      el["rejilla-guias"].appendChild(vacio);
      return;
    }

    estado.guias.forEach((guia) => {
      const ambito = guia.ambito || "lenguaje";
      const totalPasos = Array.isArray(guia.pasos) ? guia.pasos.length : 4;

      const card = document.createElement("article");
      card.className = "tarjeta-guia";
      card.dataset.ambito = ambito;
      if (guia.id === estado.guiaActivaId) {
        card.classList.add("activa");
      }

      const encabezado = document.createElement("div");
      encabezado.className = "guia-encabezado";

      const medallon = document.createElement("span");
      medallon.className = "guia-medallon";
      medallon.setAttribute("aria-hidden", "true");
      medallon.textContent = guia.icono || "📘";

      const metaBloque = document.createElement("div");
      metaBloque.className = "guia-meta-bloque";

      const tagAmbito = document.createElement("span");
      tagAmbito.className = "etiqueta-ambito";
      tagAmbito.textContent = nombreLegibleAmbito(ambito);

      const textoPasos = document.createElement("span");
      textoPasos.className = "guia-pasos-texto numero-tabular";
      textoPasos.textContent = formatearCantidad(totalPasos, "paso corto", "pasos cortos");

      metaBloque.appendChild(tagAmbito);
      metaBloque.appendChild(textoPasos);
      encabezado.appendChild(medallon);
      encabezado.appendChild(metaBloque);

      const titulo = document.createElement("h3");
      titulo.className = "guia-titulo";
      titulo.textContent = guia.titulo || "Guía educativa";

      const desc = document.createElement("p");
      desc.className = "guia-desc";
      desc.textContent = guia.descripcion_corta || "Aprende paso a paso con calma y apoyo visual.";

      const acciones = document.createElement("div");
      acciones.className = "guia-acciones";

      const btnEmpezar = document.createElement("button");
      btnEmpezar.type = "button";
      btnEmpezar.className = "btn-primario btn-tactil";
      btnEmpezar.textContent = "Empezar guía";
      btnEmpezar.addEventListener("click", () => {
        iniciarGuia(guia.id);
      });

      const btnCompartir = document.createElement("button");
      btnCompartir.type = "button";
      btnCompartir.className = "btn-secundario btn-tactil";
      btnCompartir.textContent = "Compartir";
      btnCompartir.setAttribute("aria-label", `Compartir guía ${guia.titulo || "educativa"}`);
      btnCompartir.addEventListener("click", () => {
        abrirModalCompartir(guia);
      });

      acciones.appendChild(btnEmpezar);
      acciones.appendChild(btnCompartir);

      card.appendChild(encabezado);
      card.appendChild(titulo);
      card.appendChild(desc);
      card.appendChild(acciones);
      el["rejilla-guias"].appendChild(card);
    });
  }

  function mostrarVista(vista) {
    detenerModoConversacionVoz("");

    const destino = (vista === "mision" || vista === "guias") ? vista : "chat";
    estado.vistaActual = destino;

    el["panel-chat"].hidden = destino !== "chat";
    el["panel-mision"].hidden = destino !== "mision";
    el["panel-guias"].hidden = destino !== "guias";

    el["btn-tab-chat"].setAttribute("aria-current", destino === "chat" ? "page" : "false");
    el["btn-tab-mision"].setAttribute("aria-current", destino === "mision" ? "page" : "false");
    el["btn-tab-guias"].setAttribute("aria-current", destino === "guias" ? "page" : "false");

    if (destino === "chat") {
      document.title = "Chat con Apolo | Apolo Educativo";
      renderizarHiloChat();
      desplazarChatAlFinal();
      if (el["titulo-chat"] && typeof el["titulo-chat"].focus === "function") {
        el["titulo-chat"].focus({ preventScroll: true });
      }
    } else if (destino === "mision") {
      const guia = obtenerGuiaPorId(estado.guiaActivaId);
      document.title = guia ? `${guia.titulo} | Apolo Educativo` : "Guía paso a paso | Apolo Educativo";
      if (el["titulo-mision-activa"] && typeof el["titulo-mision-activa"].focus === "function") {
        el["titulo-mision-activa"].focus({ preventScroll: true });
      }
    } else {
      document.title = "Elegir guía | Apolo Educativo";
      renderizarGuias();
    }
  }

  /* ==================== FLUJO DE API Y SESIÓN ==================== */
  async function cargarSalud() {
    try {
      const datos = await apiFetch("/api/salud");
      estado.salud = datos;
    } catch (_) {
      // Mantenemos valores por defecto seguros si /api/salud aún no responde
    }
  }

  function limpiarParametroGuiaUrl() {
    try {
      const url = new URL(window.location.href);
      if (url.searchParams.has("guia")) {
        url.searchParams.delete("guia");
        const nueva = `${url.pathname}${url.search}${url.hash}`;
        window.history.replaceState({}, document.title, nueva);
      }
    } catch (_) {}
  }

  function actualizarBannerGuiaCompartida(guiaLink) {
    if (!el["texto-guia-compartida"] || !el["banner-guia-compartida"]) return;
    if (guiaLink) {
      el["texto-guia-compartida"].textContent = `Guía lista: ${guiaLink.icono || "🎯"} ${guiaLink.titulo}`;
      el["banner-guia-compartida"].hidden = false;
    } else {
      el["texto-guia-compartida"].textContent = "⚠️ Ese enlace de guía ya no está disponible, pero al entrar podrás elegir otra guía.";
      el["banner-guia-compartida"].hidden = false;
    }
  }

  async function asegurarGuiaCargada(guiaId) {
    const id = String(guiaId || "").trim();
    if (!id) return null;

    const existente = obtenerGuiaPorId(id);
    if (existente) return existente;

    try {
      const datos = await apiFetch("/api/guias/" + encodeURIComponent(id));
      if (datos && datos.guia && datos.guia.id) {
        if (!obtenerGuiaPorId(datos.guia.id)) {
          estado.guias.push(datos.guia);
        }
        renderizarGuias();
        if (estado.guiaCompartidaUrl && estado.guiaCompartidaUrl === datos.guia.id) {
          actualizarBannerGuiaCompartida(datos.guia);
        }
        return datos.guia;
      }
    } catch (_) {
      return null;
    }
    return null;
  }

  async function cargarGuias() {
    const datos = await apiFetch("/api/guias");
    estado.guias = (datos && Array.isArray(datos.guias)) ? datos.guias : [];

    if (estado.guiaCompartidaUrl) {
      let guiaLink = obtenerGuiaPorId(estado.guiaCompartidaUrl);
      if (!guiaLink) {
        guiaLink = await asegurarGuiaCargada(estado.guiaCompartidaUrl);
      }
      actualizarBannerGuiaCompartida(guiaLink);
    }

    renderizarGuias();
  }

  async function abrirDestinoInicialTrasLogin(promesaGuias = null) {
    estado.ocupado = false;

    if (estado.guiaCompartidaUrl) {
      const guiaIdObjetivo = estado.guiaCompartidaUrl;
      if (promesaGuias) {
        await promesaGuias;
      } else if (estado.guias.length === 0) {
        await cargarGuias().catch(() => {});
      }

      const guia = await asegurarGuiaCargada(guiaIdObjetivo);
      estado.guiaCompartidaUrl = "";
      if (guia) {
        await iniciarGuia(guia.id);
        return;
      }

      limpiarParametroGuiaUrl();
      mostrarVista("guias");
      mostrarError("No encontramos esa guía compartida (puede ser un enlace antiguo). Aquí puedes elegir cualquiera de las guías disponibles.");
      return;
    }

    mostrarVista("chat");
    if (promesaGuias) {
      void promesaGuias;
    }
  }

  async function cargarProgreso() {
    try {
      const datos = await apiFetch("/api/progreso");
      if (datos.usuario) {
        estado.usuario = datos.usuario;
        actualizarCabeceraUsuario();
      }
      if (datos.progreso) {
        actualizarLogros(datos.progreso);
        if (datos.progreso.guia_activa) {
          estado.guiaActivaId = datos.progreso.guia_activa;
        }
      }
    } catch (_) {}
  }

  function completarInicioSesion(datos) {
    estado.ocupado = false;
    estado.token = datos.token || "";
    guardarStorage(CLAVE_TOKEN, estado.token);
    estado.usuario = datos.usuario || null;
    actualizarCabeceraUsuario();
    if (datos.progreso) {
      actualizarLogros(datos.progreso);
      if (datos.progreso.guia_activa) {
        estado.guiaActivaId = datos.progreso.guia_activa;
      }
    }
    el["vista-bienvenida"].hidden = true;
    el["vista-estudio"].hidden = false;
  }

  function obtenerNombreElegidoActual() {
    const escrito = el["input-nombre-propio"] ? el["input-nombre-propio"].value.trim() : "";
    return escrito || estado.nombreElegido || "Explorador";
  }

  async function entrarComoInvitado(nombre) {
    const nombreFinal = String(nombre || "").trim().slice(0, 40) || "Explorador";
    el["btn-entrar-nino"].disabled = true;
    mostrarEstadoSuave(el["estado-bienvenida"], "Preparando tu espacio tranquilo…");
    try {
      const datos = await apiFetch("/api/auth/invitado", {
        method: "POST",
        body: JSON.stringify({ nombre: nombreFinal })
      });
      completarInicioSesion(datos);
      mostrarEstadoSuave(el["estado-bienvenida"], "");

      const promesaGuias = estado.guias.length > 0
        ? Promise.resolve()
        : cargarGuias().catch(() => {});

      await abrirDestinoInicialTrasLogin(promesaGuias);
    } catch (error) {
      mostrarEstadoSuave(el["estado-bienvenida"], error.message, true);
      anunciar(error.message, true);
    } finally {
      el["btn-entrar-nino"].disabled = false;
    }
  }

  async function autenticarOAuth(payload) {
    const datos = await apiFetch("/api/auth/oauth", {
      method: "POST",
      body: JSON.stringify(payload)
    });
    completarInicioSesion(datos);
    const tareas = [];
    if (estado.guias.length === 0) {
      tareas.push(cargarGuias().catch(() => {}));
    }
    if (!datos.progreso) {
      tareas.push(cargarProgreso());
    }
    if (tareas.length > 0) {
      await Promise.all(tareas);
    }
    return datos;
  }

  async function iniciarGuia(guiaId) {
    const guia = obtenerGuiaPorId(guiaId);
    estado.guiaActivaId = guiaId;
    ocultarCelebracion();
    ocultarError();

    if (guia) {
      el["icono-mision-activa"].textContent = guia.icono || "🌟";
      el["titulo-mision-activa"].textContent = guia.titulo || "Tu misión con Apolo";
    }

    mostrarVista("mision");
    await enviarMensajeChat({
      mensaje: guia ? `Quiero empezar la guía: ${guia.titulo}` : "Quiero empezar esta misión",
      accion_boton: "iniciar_guia",
      guia_id: guiaId,
      modo: "guia"
    });
  }

  function procesarRespuestaChatLibre(respuesta, leerAuto = true, { autoReescuchar = false } = {}) {
    if (!respuesta) return;
    const textoApolo = String(respuesta.mensaje_corto || "Estoy aquí para ayudarte paso a paso.").trim();

    estado.chatMensajes.push({
      rol: "apolo",
      texto: textoApolo,
      texto_voz: respuesta.texto_voz || textoApolo,
      reto_visual: String(respuesta.reto_visual || "").trim(),
      pistaAbierta: false
    });
    renderizarHiloChat();

    if (leerAuto && estado.autoVoz) {
      hablar(respuesta.texto_voz || textoApolo, null, {
        autoReescuchar,
        contextoReescucha: autoReescuchar ? "chat" : null
      });
    }
  }

  async function enviarMensajeChat({ mensaje, accion_boton = null, guia_id = null, modo = "guia" }) {
    if (estado.ocupado) return;
    const texto = String(mensaje || "").trim();
    if (!texto && !accion_boton) return;

    detenerAudioApolo();
    ocultarError();

    const esChatLibre = modo === "chat";
    actualizarEstadoPensando(
      true,
      esChatLibre ? "Apolo está escribiendo…" : "Apolo está preparando tu paso…",
      esChatLibre ? "chat" : "guia"
    );

    if (esChatLibre && texto) {
      estado.chatMensajes.push({ rol: "usuario", texto });
      renderizarHiloChat();
    }

    try {
      const payload = esChatLibre
        ? {
            mensaje: texto,
            accion_boton,
            guia_id: null,
            modo: "chat",
            via: "chat_libre"
          }
        : {
            mensaje: texto,
            accion_boton,
            guia_id: guia_id || estado.guiaActivaId || null,
            modo: "guia",
            via: "pwa"
          };

      const datos = await apiFetch("/api/chat", {
        method: "POST",
        body: JSON.stringify(payload)
      });

      if (datos.progreso) {
        actualizarLogros(datos.progreso);
      }

      if (datos.respuesta) {
        if (esChatLibre) {
          procesarRespuestaChatLibre(datos.respuesta, true);
        } else {
          renderizarRespuestaGuia(datos.respuesta, true);
        }
      }
    } catch (error) {
      mostrarError(error.message);
    } finally {
      actualizarEstadoPensando(false, "", esChatLibre ? "chat" : "guia");
    }
  }

  async function reiniciarGuiaActual() {
    if (estado.ocupado) return;
    detenerAudioApolo();
    ocultarError();
    ocultarCelebracion();
    actualizarEstadoPensando(true, "Reiniciando tu guía desde el paso 1…", "guia");

    try {
      const datos = await apiFetch("/api/progreso/reiniciar", {
        method: "POST",
        body: JSON.stringify({ guia_id: estado.guiaActivaId || null })
      });
      if (datos && datos.progreso) {
        actualizarLogros(datos.progreso);
      }
    } catch (error) {
      mostrarError(error.message);
      actualizarEstadoPensando(false, "", "guia");
      return;
    }

    actualizarEstadoPensando(false, "", "guia");
    if (estado.guiaActivaId) {
      await iniciarGuia(estado.guiaActivaId);
    }
  }

  /* ==================== MICRÓFONO INTELIGENTE CON VAD Y CONVERSACIÓN CONTINUA ==================== */
  function detenerPistasAudio() {
    if (estado.streamAudio) {
      estado.streamAudio.getTracks().forEach((track) => track.stop());
      estado.streamAudio = null;
    }
  }

  function limpiarTimerReescucha() {
    if (estado.timerReescucha) {
      clearTimeout(estado.timerReescucha);
      estado.timerReescucha = null;
    }
  }

  function limpiarTimerOcultarEstadoMic() {
    if (estado.timerOcultarEstadoMic) {
      clearTimeout(estado.timerOcultarEstadoMic);
      estado.timerOcultarEstadoMic = null;
    }
  }

  function detenerVad() {
    if (estado.timerVad) {
      clearInterval(estado.timerVad);
      estado.timerVad = null;
    }
    if (estado.audioCtxVad) {
      try {
        estado.audioCtxVad.close().catch(() => {});
      } catch (_) {}
      estado.audioCtxVad = null;
    }
  }

  function vistaPermiteReescucha(contexto) {
    if (el["vista-estudio"].hidden) return false;
    if (document.querySelector("dialog[open]")) return false;
    if (contexto === "chat") return estado.vistaActual === "chat";
    if (contexto === "guia") return estado.vistaActual === "mision";
    return false;
  }

  function programarReescuchaContinua(contexto) {
    limpiarTimerReescucha();
    if (!estado.modoConversacionVoz || estado.grabando || estado.ocupado) return;
    if (!vistaPermiteReescucha(contexto)) return;

    estado.timerReescucha = setTimeout(() => {
      estado.timerReescucha = null;
      if (!estado.modoConversacionVoz || estado.grabando || estado.ocupado) return;
      if (!vistaPermiteReescucha(contexto)) return;
      iniciarEscuchaContinua(contexto);
    }, REESCUCHA_PAUSA_MS);
  }

  function actualizarUiMicrofono(grabando, textoEstado, contexto = estado.contextoMic) {
    estado.grabando = grabando;
    limpiarTimerOcultarEstadoMic();

    const mostrarEnviarAhora = Boolean(grabando && estado.vadDetectoVoz);
    const mostrarCancelar = Boolean(grabando || estado.modoConversacionVoz);

    if (contexto === "chat") {
      el["btn-chat-microfono"].setAttribute("aria-pressed", String(grabando));
      el["btn-chat-microfono"].setAttribute(
        "aria-label",
        grabando ? "Apagar y cancelar micrófono" : "Hablar con Apolo por micrófono"
      );
      el["btn-chat-microfono"].setAttribute(
        "title",
        grabando ? "Apagar micrófono" : "Hablar con Apolo"
      );
      el["icono-chat-mic"].textContent = grabando ? "⏹️" : "🎤";

      if (el["btn-chat-enviar-voz"]) {
        el["btn-chat-enviar-voz"].hidden = !mostrarEnviarAhora;
      }
      if (el["btn-chat-cancelar-mic"]) {
        el["btn-chat-cancelar-mic"].hidden = !mostrarCancelar;
      }

      if (grabando) {
        if (el["chat-barra-voz"]) el["chat-barra-voz"].hidden = false;
        el["texto-chat-estado-mic"].textContent = textoEstado || "Te escucho… habla con naturalidad";
      } else if (estado.modoConversacionVoz) {
        if (el["chat-barra-voz"]) el["chat-barra-voz"].hidden = false;
        el["texto-chat-estado-mic"].textContent = textoEstado || "Conversación de voz activa…";
      } else if (textoEstado) {
        if (el["chat-barra-voz"]) el["chat-barra-voz"].hidden = false;
        el["texto-chat-estado-mic"].textContent = textoEstado;
        estado.timerOcultarEstadoMic = setTimeout(() => {
          estado.timerOcultarEstadoMic = null;
          if (!estado.grabando && !estado.modoConversacionVoz && el["chat-barra-voz"]) {
            el["chat-barra-voz"].hidden = true;
          }
        }, 3000);
      } else if (el["chat-barra-voz"]) {
        el["chat-barra-voz"].hidden = true;
      }
    } else {
      el["btn-hablar"].setAttribute("aria-pressed", String(grabando));
      el["icono-microfono"].textContent = grabando ? "⏹️" : "🎤";
      el["texto-microfono"].textContent = grabando
        ? "Apagar micrófono"
        : "Hablar con Apolo";
      if (el["btn-guia-enviar-voz"]) {
        el["btn-guia-enviar-voz"].hidden = !mostrarEnviarAhora;
      }
      if (el["btn-guia-cancelar-mic"]) {
        el["btn-guia-cancelar-mic"].hidden = !mostrarCancelar;
      }
      if (textoEstado) {
        el["estado-microfono"].textContent = textoEstado;
      } else if (!grabando && !estado.modoConversacionVoz) {
        el["estado-microfono"].textContent = "Toca el botón verde para conversar manos libres. Al pausar se envía solo.";
      }
    }
  }

  function cancelarGrabacionSilenciosa(textoEstado = "") {
    limpiarTimerReescucha();
    estado.cancelarEnvioAudio = true;
    estado.vadDetectoVoz = false;
    detenerVad();
    if (estado.mediaRecorder && estado.mediaRecorder.state !== "inactive") {
      try { estado.mediaRecorder.stop(); } catch (_) {}
    }
    if (estado.reconocimientoVoz) {
      try { estado.reconocimientoVoz.abort(); } catch (_) {}
      estado.reconocimientoVoz = null;
    }
    detenerPistasAudio();
    actualizarUiMicrofono(false, textoEstado, estado.contextoMic);
  }

  function detenerModoConversacionVoz(textoEstado = "") {
    estado.modoConversacionVoz = false;
    limpiarTimerReescucha();
    if (estado.grabando || estado.mediaRecorder || estado.reconocimientoVoz) {
      cancelarGrabacionSilenciosa(textoEstado);
    } else {
      estado.cancelarEnvioAudio = true;
      estado.vadDetectoVoz = false;
      actualizarUiMicrofono(false, textoEstado, estado.contextoMic);
    }
  }

  function enviarGrabacionAhora(contexto = estado.contextoMic) {
    if (!estado.grabando || !estado.vadDetectoVoz) {
      return;
    }
    detenerVad();
    if (estado.mediaRecorder && estado.mediaRecorder.state !== "inactive") {
      estado.cancelarEnvioAudio = false;
      actualizarUiMicrofono(false, "Enviando tu voz a Apolo…", contexto);
      try { estado.mediaRecorder.stop(); } catch (_) {}
    }
  }

  function iniciarVad(stream, contexto) {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return false;

    try {
      const ctx = new AudioCtx();
      if (ctx.state === "suspended") {
        ctx.resume().catch(() => {});
      }
      const fuente = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 512;
      analyser.smoothingTimeConstant = 0.2;
      fuente.connect(analyser);

      estado.audioCtxVad = ctx;

      const tieneFloat = typeof analyser.getFloatTimeDomainData === "function";
      const muestrasFloat = tieneFloat ? new Float32Array(analyser.fftSize) : null;
      const muestrasByte = tieneFloat ? null : new Uint8Array(analyser.fftSize);

      const inicioTs = Date.now();
      let ultimoSonidoTs = inicioTs;
      let sumaRuido = 0;
      let lecturasRuido = 0;
      let calibrado = false;
      let umbral = 0.025;
      let msVozContinua = 0;
      let hablo = false;

      const finalizarPorSilencio = () => {
        if (!estado.vadDetectoVoz) {
          finalizarPorNoEscuchar();
          return;
        }
        detenerVad();
        if (estado.mediaRecorder && estado.mediaRecorder.state !== "inactive") {
          estado.cancelarEnvioAudio = false;
          actualizarUiMicrofono(false, "Enviando tu voz a Apolo…", contexto);
          try { estado.mediaRecorder.stop(); } catch (_) {}
        }
      };

      const finalizarPorNoEscuchar = () => {
        estado.modoConversacionVoz = false;
        estado.cancelarEnvioAudio = true;
        estado.vadDetectoVoz = false;
        detenerVad();
        if (estado.mediaRecorder && estado.mediaRecorder.state !== "inactive") {
          try { estado.mediaRecorder.stop(); } catch (_) {}
        }
        actualizarUiMicrofono(
          false,
          "Micrófono en pausa. Tócalo cuando quieras seguir hablando.",
          contexto
        );
      };

      estado.timerVad = setInterval(() => {
        if (!estado.grabando) {
          detenerVad();
          return;
        }

        const ahora = Date.now();
        const transcurrido = ahora - inicioTs;

        let sumaCuadrados = 0;
        if (tieneFloat && muestrasFloat) {
          analyser.getFloatTimeDomainData(muestrasFloat);
          for (let i = 0; i < muestrasFloat.length; i += 1) {
            const v = muestrasFloat[i];
            sumaCuadrados += v * v;
          }
        } else if (muestrasByte) {
          analyser.getByteTimeDomainData(muestrasByte);
          for (let i = 0; i < muestrasByte.length; i += 1) {
            const v = (muestrasByte[i] - 128) / 128;
            sumaCuadrados += v * v;
          }
        }

        const len = tieneFloat ? muestrasFloat.length : muestrasByte.length;
        const rms = Math.sqrt(sumaCuadrados / len);

        if (!calibrado) {
          sumaRuido += rms;
          lecturasRuido += 1;
          if (transcurrido >= VAD_CALIBRACION_MS) {
            const piso = lecturasRuido > 0 ? (sumaRuido / lecturasRuido) : 0.01;
            umbral = Math.min(0.08, Math.max(0.018, piso * 2.8 + 0.012));
            calibrado = true;
          }
          return;
        }

        if (rms > umbral) {
          if (!hablo) {
            msVozContinua += VAD_INTERVALO_MS;
            if (msVozContinua >= VAD_INICIO_VOZ_MS) {
              hablo = true;
              estado.vadDetectoVoz = true;
              ultimoSonidoTs = ahora;
              actualizarUiMicrofono(
                true,
                "Escuchándote… se enviará solo al pausar",
                contexto
              );
            }
          } else {
            ultimoSonidoTs = ahora;
          }
        } else if (!hablo) {
          msVozContinua = Math.max(0, msVozContinua - VAD_INTERVALO_MS);
        }

        if (hablo && (ahora - ultimoSonidoTs >= VOZ_SILENCIO_MS)) {
          finalizarPorSilencio();
        } else if (!hablo && transcurrido >= VOZ_ESPERA_MS) {
          finalizarPorNoEscuchar();
        } else if (transcurrido >= VOZ_MAXIMO_MS) {
          if (hablo) {
            finalizarPorSilencio();
          } else {
            finalizarPorNoEscuchar();
          }
        }
      }, VAD_INTERVALO_MS);
      return true;
    } catch (_) {
      detenerVad();
      return false;
    }
  }

  function elegirMimeAudio() {
    if (!("MediaRecorder" in window) || typeof MediaRecorder.isTypeSupported !== "function") {
      return "";
    }
    const candidatos = [
      "audio/webm;codecs=opus",
      "audio/webm",
      "audio/mp4",
      "audio/ogg;codecs=opus"
    ];
    return candidatos.find((tipo) => MediaRecorder.isTypeSupported(tipo)) || "";
  }

  async function enviarAudioVoz(blobAudio, contexto) {
    const esChatLibre = contexto === "chat";
    if (!blobAudio || blobAudio.size < AUDIO_MINIMO_BYTES) {
      estado.modoConversacionVoz = false;
      actualizarUiMicrofono(
        false,
        "Micrófono en pausa. Tócalo cuando quieras seguir hablando.",
        contexto
      );
      return;
    }

    ocultarError();
    actualizarEstadoPensando(
      true,
      esChatLibre ? "Apolo está escuchando tu audio…" : "Apolo está procesando tu voz…",
      esChatLibre ? "chat" : "guia"
    );

    const formData = new FormData();
    const extension = blobAudio.type.includes("mp4") ? "m4a" : (blobAudio.type.includes("ogg") ? "ogg" : "webm");
    formData.append("audio", blobAudio, `voz-apolo.${extension}`);
    formData.append("modo", esChatLibre ? "chat" : "guia");
    if (!esChatLibre && estado.guiaActivaId) {
      formData.append("guia_id", estado.guiaActivaId);
    }

    let debeReescucharInmediato = false;

    try {
      const datos = await apiFetch("/api/voz", {
        method: "POST",
        body: formData
      });

      if (datos.progreso) {
        actualizarLogros(datos.progreso);
      }

      const quiereAutoReescuchar = Boolean(estado.modoConversacionVoz);
      const hablaraEnVoz = Boolean(datos.respuesta && estado.autoVoz);

      if (esChatLibre) {
        if (datos.transcripcion) {
          estado.chatMensajes.push({ rol: "usuario", texto: datos.transcripcion });
          renderizarHiloChat();
        }
        if (datos.respuesta) {
          procesarRespuestaChatLibre(datos.respuesta, true, {
            autoReescuchar: quiereAutoReescuchar
          });
        }
        if (!quiereAutoReescuchar && el["chat-barra-voz"]) {
          el["chat-barra-voz"].hidden = true;
        }
      } else {
        if (datos.transcripcion) {
          el["texto-transcripcion"].textContent = `Dijiste: «${datos.transcripcion}»`;
          el["texto-transcripcion"].hidden = false;
        }
        if (datos.respuesta) {
          renderizarRespuestaGuia(datos.respuesta, true, {
            autoReescuchar: quiereAutoReescuchar
          });
        }
        el["estado-microfono"].textContent = quiereAutoReescuchar
          ? "Conversación continua activa. Te volveré a escuchar al terminar de hablar."
          : "¡Listo! Toca el botón verde para volver a hablar.";
      }

      if (quiereAutoReescuchar && !hablaraEnVoz) {
        debeReescucharInmediato = true;
      }
    } catch (error) {
      estado.modoConversacionVoz = false;
      mostrarError(error.message);
      if (!esChatLibre) {
        el["estado-microfono"].textContent = "Hubo un problema con el audio. Intenta otra vez o usa los botones.";
      }
      actualizarUiMicrofono(false, "", contexto);
    } finally {
      actualizarEstadoPensando(false, "", esChatLibre ? "chat" : "guia");
      if (debeReescucharInmediato) {
        programarReescuchaContinua(contexto);
      }
    }
  }

  function iniciarReconocimientoRespaldo(contexto) {
    const Reconocimiento = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Reconocimiento) {
      estado.modoConversacionVoz = false;
      mostrarError("Tu navegador no permite grabar voz aquí. Usa el teclado o los botones.");
      return;
    }

    const rec = new Reconocimiento();
    rec.lang = "es-VE";
    rec.interimResults = false;
    rec.maxAlternatives = 1;
    estado.reconocimientoVoz = rec;
    estado.contextoMic = contexto;

    let huboResultado = false;

    rec.onstart = () => {
      actualizarUiMicrofono(true, "Te escucho… habla con naturalidad", contexto);
    };
    rec.onresult = (evento) => {
      const frase = evento.results?.[0]?.[0]?.transcript || "";
      if (frase.trim()) {
        huboResultado = true;
        if (contexto === "guia") {
          el["texto-transcripcion"].textContent = `Dijiste: «${frase}»`;
          el["texto-transcripcion"].hidden = false;
        }
        enviarMensajeChat({ mensaje: frase, modo: contexto });
      }
    };
    rec.onerror = (evento) => {
      estado.modoConversacionVoz = false;
      const sinVoz = evento && (evento.error === "no-speech" || evento.error === "aborted");
      actualizarUiMicrofono(
        false,
        sinVoz
          ? "Micrófono en pausa. Tócalo cuando quieras seguir hablando."
          : "No pude escucharte bien. Intenta otra vez.",
        contexto
      );
    };
    rec.onend = () => {
      estado.reconocimientoVoz = null;
      if (!huboResultado) {
        actualizarUiMicrofono(false, "", contexto);
      }
    };

    try {
      rec.start();
    } catch (_) {
      estado.reconocimientoVoz = null;
      estado.modoConversacionVoz = false;
      actualizarUiMicrofono(false, "No se pudo iniciar el micrófono.", contexto);
    }
  }

  async function iniciarEscuchaContinua(contexto = "chat") {
    if (estado.ocupado || estado.grabando) return;
    limpiarTimerReescucha();

    /* Barge-in real: calla inmediatamente la voz de Apolo cuando el niño habla */
    detenerAudioApolo();
    estado.contextoMic = contexto;
    estado.cancelarEnvioAudio = false;
    estado.vadDetectoVoz = false;

    const soportaAudioContext = Boolean(window.AudioContext || window.webkitAudioContext);
    if (
      soportaAudioContext &&
      navigator.mediaDevices &&
      typeof navigator.mediaDevices.getUserMedia === "function" &&
      "MediaRecorder" in window
    ) {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true
          }
        });

        /* Si el usuario canceló mientras esperaba permiso del micrófono */
        if (!estado.modoConversacionVoz) {
          stream.getTracks().forEach((track) => track.stop());
          return;
        }

        estado.streamAudio = stream;
        estado.fragmentosAudio = [];
        const mime = elegirMimeAudio();
        const recorder = mime
          ? new MediaRecorder(stream, { mimeType: mime })
          : new MediaRecorder(stream);

        recorder.addEventListener("dataavailable", (evento) => {
          if (evento.data && evento.data.size > 0) {
            estado.fragmentosAudio.push(evento.data);
          }
        });

        recorder.addEventListener("stop", () => {
          const tipoFinal = recorder.mimeType || mime || "audio/webm";
          const fragmentos = estado.fragmentosAudio.slice();
          const cancelado = estado.cancelarEnvioAudio;
          const detectoVoz = estado.vadDetectoVoz;
          const ctxOrigen = estado.contextoMic;

          estado.fragmentosAudio = [];
          estado.cancelarEnvioAudio = false;
          estado.vadDetectoVoz = false;
          detenerVad();
          detenerPistasAudio();
          estado.mediaRecorder = null;

          /* Blindaje anti-alucinaciones: JAMÁS enviar si se canceló o si el VAD no detectó voz real */
          if (cancelado || !detectoVoz) {
            return;
          }
          const blob = new Blob(fragmentos, { type: tipoFinal });
          enviarAudioVoz(blob, ctxOrigen);
        });

        estado.mediaRecorder = recorder;
        /* Timeslice de 150ms garantiza bytes válidos incluso en respuestas cortas */
        recorder.start(150);
        actualizarUiMicrofono(true, "Te escucho… habla con naturalidad", contexto);
        anunciar("Micrófono encendido. Te estoy escuchando.");

        const vadOk = iniciarVad(stream, contexto);
        if (!vadOk) {
          /* Sin VAD confiable, cancelamos para no mandar silencio a Whisper y pasamos a respaldo */
          cancelarGrabacionSilenciosa("");
          iniciarReconocimientoRespaldo(contexto);
        }
        return;
      } catch (_) {
        detenerVad();
        detenerPistasAudio();
      }
    }

    iniciarReconocimientoRespaldo(contexto);
  }

  async function alternarMicrofono(contexto = "chat") {
    if (estado.ocupado && !estado.grabando) return;

    /* Tocar el botón mientras escucha = APAGAR / CANCELAR (cero envíos fantasma) */
    if (estado.grabando) {
      detenerModoConversacionVoz("Micrófono apagado.");
      anunciar("Micrófono cancelado.");
      return;
    }

    estado.modoConversacionVoz = true;
    await iniciarEscuchaContinua(contexto);
  }

  /* ==================== MOCHILA DE PROGRESO (PC -> CELULAR SIN SER PROFESOR) ==================== */
  function limpiarParametroPaseUrl() {
    try {
      const url = new URL(window.location.href);
      if (url.searchParams.has("pase")) {
        url.searchParams.delete("pase");
        const nueva = `${url.pathname}${url.search}${url.hash}`;
        window.history.replaceState({}, document.title, nueva);
      }
    } catch (_) {}
  }

  function construirTextoMochila(codigo, urlMochila) {
    const nombre = (estado.usuario && estado.usuario.nombre) ? estado.usuario.nombre : "mi";
    const parteCodigo = codigo ? ` Código: ${codigo}.` : "";
    return `Aquí tienes el progreso de ${nombre} en Apolo Educativo.${parteCodigo} Abre este enlace en tu celular para seguir donde quedaste: ${urlMochila}`;
  }

  async function cargarDatosMochila() {
    if (!estado.token) return;
    el["mochila-contenido"].hidden = true;
    el["mochila-resumen"].hidden = true;
    mostrarEstadoSuave(el["mochila-estado-google"], "");
    mostrarEstadoSuave(el["mochila-estado"], "Preparando tu código de progreso…");

    try {
      const datos = await apiFetch("/api/progreso/mochila", {
        method: "POST"
      });
      estado.mochilaActual = datos;

      const codigo = String(datos.codigo || "").trim();
      const urlBase = (estado.salud && estado.salud.public_app_url)
        ? estado.salud.public_app_url.replace(/\/+$/, "")
        : window.location.origin;
      const urlMochila = String(
        datos.url_mochila || (datos.pase ? `${urlBase}/?pase=${encodeURIComponent(datos.pase)}` : urlBase)
      );

      el["mochila-codigo"].textContent = codigo || "------";
      el["input-enlace-mochila"].value = urlMochila;

      const textoInvitacion = construirTextoMochila(codigo, urlMochila);
      const textoSinUrl = codigo
        ? `Continúa mi progreso en Apolo Educativo (Código: ${codigo}):`
        : "Continúa mi progreso en Apolo Educativo:";
      el["enlace-mochila-whatsapp"].href = `https://wa.me/?text=${encodeURIComponent(textoInvitacion)}`;
      el["enlace-mochila-telegram"].href = `https://t.me/share/url?url=${encodeURIComponent(urlMochila)}&text=${encodeURIComponent(textoSinUrl)}`;

      if (navigator.share) {
        el["btn-mochila-compartir-nativo"].hidden = false;
        el["btn-mochila-compartir-nativo"].onclick = () => {
          navigator.share({
            title: "Mi progreso en Apolo Educativo",
            text: textoSinUrl,
            url: urlMochila
          }).catch(() => {});
        };
      } else {
        el["btn-mochila-compartir-nativo"].hidden = true;
      }

      const resumen = datos.resumen || {};
      const nombreRes = String(resumen.nombre || (estado.usuario && estado.usuario.nombre) || "Explorador");
      const estrellasRes = Number(resumen.estrellas ?? estado.progreso.estrellas ?? 0);
      const medallasRes = Array.isArray(resumen.medallas)
        ? resumen.medallas.length
        : (Array.isArray(estado.progreso.medallas) ? estado.progreso.medallas.length : 0);
      el["mochila-resumen"].textContent = `🎒 ${nombreRes} · ${formatearCantidad(estrellasRes, "estrella", "estrellas")} · ${formatearCantidad(medallasRes, "medalla", "medallas")}`;
      el["mochila-resumen"].hidden = false;

      if (el["mochila-bloque-google"]) {
        el["mochila-bloque-google"].hidden = esSesionGoogleOAuth(estado.usuario);
      }

      mostrarEstadoSuave(el["mochila-estado"], "");
      el["mochila-contenido"].hidden = false;
    } catch (error) {
      mostrarEstadoSuave(
        el["mochila-estado"],
        (error && error.message) || "No pude generar tu código de mochila ahora. Intenta otra vez.",
        true
      );
    }
  }

  function abrirModalMochila() {
    detenerModoConversacionVoz("");
    if (!el["modal-mochila"].open) {
      el["modal-mochila"].showModal();
    }
    cargarDatosMochila();
  }

  async function restaurarProgresoPorMochila(codigoOPase, { desdeUrl = false } = {}) {
    let valor = String(codigoOPase || "").trim();
    if (!valor) {
      mostrarEstadoSuave(
        el["estado-restaurar-mochila"],
        "Escribe el código corto que aparece en tu PC (ejemplo: AP-7K4M).",
        true
      );
      if (el["input-codigo-mochila"]) el["input-codigo-mochila"].focus();
      return false;
    }

    /* Solo pasar a mayúsculas si es código corto (no tocar tokens firmados con '.') */
    if (!desdeUrl && !valor.includes(".")) {
      valor = valor.toUpperCase();
    }

    const nodoEstado = desdeUrl ? el["estado-bienvenida"] : el["estado-restaurar-mochila"];
    if (!desdeUrl && el["btn-restaurar-mochila"]) {
      el["btn-restaurar-mochila"].disabled = true;
    }
    mostrarEstadoSuave(
      nodoEstado,
      desdeUrl ? "Recuperando tu progreso…" : "Buscando tu mochila de progreso…"
    );

    try {
      const datos = await apiFetch("/api/progreso/restaurar", {
        method: "POST",
        body: JSON.stringify({ codigo_o_pase: valor })
      });

      completarInicioSesion(datos);
      mostrarEstadoSuave(el["estado-bienvenida"], "");
      mostrarEstadoSuave(el["estado-restaurar-mochila"], "");
      if (el["input-codigo-mochila"]) {
        el["input-codigo-mochila"].value = "";
      }
      if (el["bloque-traer-progreso"]) {
        el["bloque-traer-progreso"].open = false;
      }

      const promesaGuias = estado.guias.length > 0
        ? Promise.resolve()
        : cargarGuias().catch(() => {});

      await abrirDestinoInicialTrasLogin(promesaGuias);

      const nombre = (estado.usuario && estado.usuario.nombre) ? estado.usuario.nombre : "Explorador";
      mostrarAvisoAlegre(`¡Bienvenido de vuelta, ${nombre}! Recuperamos tu progreso.`, 4800);
      return true;
    } catch (error) {
      mostrarEstadoSuave(
        nodoEstado,
        (error && error.message) || "No encontramos ese código de progreso. Revísalo e intenta otra vez.",
        true
      );
      anunciar(
        (error && error.message) || "No encontramos ese código de progreso.",
        true
      );
      return false;
    } finally {
      if (!desdeUrl && el["btn-restaurar-mochila"]) {
        el["btn-restaurar-mochila"].disabled = false;
      }
    }
  }

  /* ==================== COMPARTIR GUÍAS Y COPIA ACCESIBLE ==================== */
  function abrirModalCompartir(guia) {
    detenerModoConversacionVoz("");
    const enlaceInfo = guia.enlace_compartir || {};
    const urlDirecta = enlaceInfo.url_directa || construirUrlGuia(guia.id);
    const textoInvitacion = enlaceInfo.texto_invitacion || `Prueba la guía «${guia.titulo}» en Apolo Educativo:`;
    const textoCompleto = `${textoInvitacion} ${urlDirecta}`;

    el["compartir-descripcion"].textContent = `Comparte «${guia.titulo}» para abrir esta guía directamente.`;
    el["input-enlace-compartir"].value = urlDirecta;

    el["enlace-whatsapp"].href = enlaceInfo.whatsapp || `https://wa.me/?text=${encodeURIComponent(textoCompleto)}`;
    el["enlace-telegram"].href = enlaceInfo.telegram || `https://t.me/share/url?url=${encodeURIComponent(urlDirecta)}&text=${encodeURIComponent(textoInvitacion)}`;

    if (navigator.share) {
      el["btn-compartir-nativo"].hidden = false;
      el["btn-compartir-nativo"].onclick = () => {
        navigator.share({
          title: `Apolo Educativo: ${guia.titulo}`,
          text: textoInvitacion,
          url: urlDirecta
        }).catch(() => {});
      };
    } else {
      el["btn-compartir-nativo"].hidden = true;
    }

    el["modal-compartir"].showModal();
  }

  function copiaLegada(texto) {
    const focoPrevio = document.activeElement;
    const campo = Object.assign(document.createElement("textarea"), { value: texto });
    campo.setAttribute("readonly", "");
    campo.style.cssText = "position:fixed;inset-block-start:0;opacity:0";
    document.body.append(campo);
    campo.select();
    try {
      return document.execCommand("copy");
    } finally {
      campo.remove();
      if (focoPrevio && typeof focoPrevio.focus === "function") {
        focoPrevio.focus({ preventScroll: true });
      }
    }
  }

  function reportarCopia(boton, ok) {
    const tip = boton.nextElementSibling;
    if (!tip) return;
    clearTimeout(estado.temporizadoresCopia.get(boton));
    boton.removeAttribute("data-copied");
    boton.removeAttribute("data-failed");

    let mensaje = ok
      ? (boton.id === "btn-copiar-codigo-mochila" ? "Código copiado" : "Enlace copiado")
      : "No se pudo copiar";
    if (mensaje === estado.ultimoMensajeCopia) {
      mensaje += "\u00A0";
    }
    estado.ultimoMensajeCopia = mensaje;

    tip.textContent = "";
    void boton.offsetWidth;
    boton.setAttribute(ok ? "data-copied" : "data-failed", "");
    requestAnimationFrame(() => {
      tip.textContent = mensaje;
    });

    estado.temporizadoresCopia.set(
      boton,
      setTimeout(() => {
        boton.removeAttribute("data-copied");
        boton.removeAttribute("data-failed");
        tip.textContent = "";
      }, 2200)
    );
  }

  async function copiarDesdeComando(boton, objetivo) {
    const texto = objetivo.matches("input, textarea")
      ? objetivo.value
      : objetivo.innerText.trim();
    if (!texto) return;

    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(texto);
      } else if (!copiaLegada(texto)) {
        throw new Error("Sin acceso al portapapeles");
      }
      reportarCopia(boton, true);
    } catch (_) {
      if (copiaLegada(texto)) {
        reportarCopia(boton, true);
      } else {
        reportarCopia(boton, false);
      }
    }
  }

  /* ==================== MODO DOCENTE / FAMILIA Y GOOGLE OAUTH ==================== */
  function cargarScriptExterno(url) {
    return new Promise((resolve, reject) => {
      if (document.querySelector(`script[src="${url}"]`)) {
        resolve();
        return;
      }
      const script = document.createElement("script");
      script.src = url;
      script.async = true;
      script.onload = resolve;
      script.onerror = () => reject(new Error("No se pudo cargar el módulo de inicio de sesión."));
      document.head.appendChild(script);
    });
  }

  function jwtVigente(token, margenSegundos = 90) {
    if (!token || typeof token !== "string") return false;
    const partes = token.split(".");
    if (partes.length < 2) return false;
    try {
      let base64 = partes[1].replace(/-/g, "+").replace(/_/g, "/");
      while (base64.length % 4 !== 0) {
        base64 += "=";
      }
      const payload = JSON.parse(atob(base64));
      if (!payload || typeof payload.exp !== "number") return false;
      const ahoraSeg = Math.floor(Date.now() / 1000);
      return payload.exp > (ahoraSeg + margenSegundos);
    } catch (_) {
      return false;
    }
  }

  async function asegurarFirebaseInicializado() {
    if (!estado.salud) {
      await cargarSalud();
    }
    const cfg = estado.salud && estado.salud.firebase_publico;
    if (!cfg || !cfg.habilitado) {
      return null;
    }

    await cargarScriptExterno("https://www.gstatic.com/firebasejs/10.14.1/firebase-app-compat.js");
    await cargarScriptExterno("https://www.gstatic.com/firebasejs/10.14.1/firebase-auth-compat.js");

    if (!estado.firebaseAuthInicializado) {
      const yaInicializado = Array.isArray(window.firebase.apps) && window.firebase.apps.length > 0;
      if (!yaInicializado) {
        window.firebase.initializeApp({
          apiKey: cfg.apiKey,
          authDomain: cfg.authDomain,
          projectId: cfg.projectId
        });
      }
      estado.firebaseAuthInicializado = true;
    }

    return window.firebase.auth();
  }

  async function obtenerFirebaseIdTokenDocente({ silencioso = false } = {}) {
    if (!estado.salud) {
      await cargarSalud();
    }
    const cfg = estado.salud && estado.salud.firebase_publico;
    const habilitado = Boolean(cfg && cfg.habilitado);

    if (habilitado) {
      try {
        const auth = await asegurarFirebaseInicializado();
        if (auth) {
          let user = auth.currentUser;
          if (!user && typeof auth.onAuthStateChanged === "function") {
            user = await new Promise((resolve) => {
              let resuelto = false;
              let cancelar = () => {};
              const finalizar = (u) => {
                if (resuelto) return;
                resuelto = true;
                clearTimeout(timer);
                try { cancelar(); } catch (_) {}
                resolve(u || null);
              };
              const timer = setTimeout(() => finalizar(null), 2200);
              try {
                cancelar = auth.onAuthStateChanged(
                  (u) => finalizar(u),
                  () => finalizar(null)
                );
              } catch (_) {
                finalizar(null);
              }
            });
          }
          if (user && typeof user.getIdToken === "function") {
            const fresco = await user.getIdToken();
            if (fresco) {
              guardarStorage(CLAVE_FIREBASE_ID_TOKEN, fresco);
              return fresco;
            }
          }
        }
      } catch (_) {}
    }

    const tokenGuardado = leerStorage(CLAVE_FIREBASE_ID_TOKEN);
    if (jwtVigente(tokenGuardado, 90)) {
      return tokenGuardado;
    }

    if (habilitado && !silencioso) {
      const auth = await asegurarFirebaseInicializado();
      if (auth) {
        const proveedor = new window.firebase.auth.GoogleAuthProvider();
        const resultado = await auth.signInWithPopup(proveedor);
        const idToken = await resultado.user.getIdToken();
        guardarStorage(CLAVE_FIREBASE_ID_TOKEN, idToken);
        await autenticarOAuth({ id_token: idToken, rol_solicitado: "docente" });
        return idToken;
      }
    }

    return "";
  }

  async function iniciarSesionGoogleFirebase(
    nodoEstado = el["profe-estado-auth"],
    {
      abrirCreadorAlEntrar = false,
      irAChatAlEntrar = false,
      rolSolicitado = "docente",
      onExito = null
    } = {}
  ) {
    if (!estado.salud) {
      await cargarSalud();
    }
    const cfg = estado.salud && estado.salud.firebase_publico;
    if (!cfg || !cfg.habilitado) {
      mostrarEstadoSuave(
        nodoEstado,
        "Google OAuth 2.0 aún no está configurado en el servidor. Intenta más tarde.",
        true
      );
      return;
    }

    if (el["btn-google-oauth"]) el["btn-google-oauth"].disabled = true;
    if (el["btn-bienvenida-google"]) el["btn-bienvenida-google"].disabled = true;
    if (el["btn-vincular-google-nino"]) el["btn-vincular-google-nino"].disabled = true;
    mostrarEstadoSuave(nodoEstado, "Abriendo ventana segura de Google (OAuth 2.0)…");
    try {
      const auth = await asegurarFirebaseInicializado();
      const proveedor = new window.firebase.auth.GoogleAuthProvider();
      const resultado = await auth.signInWithPopup(proveedor);
      const idToken = await resultado.user.getIdToken();
      guardarStorage(CLAVE_FIREBASE_ID_TOKEN, idToken);
      await autenticarOAuth({ id_token: idToken, rol_solicitado: rolSolicitado });
      mostrarEstadoSuave(nodoEstado, "");
      actualizarPanelSesionProfe();

      if (rolSolicitado === "nino") {
        anunciar("Tu progreso quedó vinculado con Google en modo estudiante.");
      } else if (esDocenteGoogle()) {
        anunciar("Sesión docente verificada con Google OAuth 2.0.");
      } else if (estadoDocenteActual() === "pendiente") {
        anunciar("Solicitud de acceso docente enviada para aprobación.");
      } else if (estadoDocenteActual() === "rechazado") {
        anunciar("Tu solicitud de acceso docente no fue aprobada.");
      }

      if (typeof onExito === "function") {
        await onExito();
        return;
      }

      if (abrirCreadorAlEntrar) {
        mostrarVista("chat");
        abrirModalProfe();
        if (esDocenteGoogle() && el["guia-idea-docente"]) {
          el["guia-idea-docente"].focus({ preventScroll: true });
        } else if (estadoDocenteActual() === "pendiente" && el["btn-comprobar-aprobacion-docente"]) {
          el["btn-comprobar-aprobacion-docente"].focus({ preventScroll: true });
        }
      } else if (irAChatAlEntrar) {
        await abrirDestinoInicialTrasLogin();
      } else if (el["modal-profe"] && el["modal-profe"].open && esDocenteAdmin()) {
        cargarSolicitudesDocentesAdmin();
      }
    } catch (error) {
      mostrarEstadoSuave(
        nodoEstado,
        (error && error.message) || "No se pudo completar el acceso con Google.",
        true
      );
    } finally {
      if (el["btn-google-oauth"]) el["btn-google-oauth"].disabled = false;
      if (el["btn-bienvenida-google"]) el["btn-bienvenida-google"].disabled = false;
      if (el["btn-vincular-google-nino"]) el["btn-vincular-google-nino"].disabled = false;
    }
  }

  function limpiarVistaPreviaIA() {
    estado.borradorGuiaIA = null;
    if (el["vista-previa-guia"]) {
      el["vista-previa-guia"].hidden = true;
    }
    if (el["previa-icono"]) el["previa-icono"].value = "";
    if (el["previa-titulo"]) el["previa-titulo"].value = "";
    if (el["previa-descripcion"]) el["previa-descripcion"].value = "";
    if (el["previa-lista-pasos"]) {
      limpiarHijos(el["previa-lista-pasos"]);
    }
  }

  function renderizarVistaPreviaGuia(borrador) {
    if (!borrador || !Array.isArray(borrador.pasos)) return;
    el["previa-icono"].value = String(borrador.icono || "🌟").trim() || "🌟";
    el["previa-titulo"].value = String(borrador.titulo || "").trim();
    el["previa-descripcion"].value = String(borrador.descripcion_corta || "").trim();

    limpiarHijos(el["previa-lista-pasos"]);
    borrador.pasos.forEach((paso, indice) => {
      const numero = Number(paso.numero) || (indice + 1);
      const li = document.createElement("li");
      li.className = "previa-paso-card";

      const cab = document.createElement("div");
      cab.className = "previa-paso-cabecera";
      const badge = document.createElement("span");
      badge.className = "previa-paso-num numero-tabular";
      badge.textContent = `Paso ${numero}`;
      cab.appendChild(badge);
      li.appendChild(cab);

      const idConsigna = `previa-consigna-${numero}`;
      const label = document.createElement("label");
      label.htmlFor = idConsigna;
      label.className = "visually-hidden";
      label.textContent = `Consigna del paso ${numero}`;
      li.appendChild(label);

      const textarea = document.createElement("textarea");
      textarea.id = idConsigna;
      textarea.className = "campo-texto previa-paso-consigna";
      textarea.rows = 2;
      textarea.maxLength = 400;
      textarea.value = String(paso.consigna || "");
      textarea.addEventListener("input", () => {
        if (estado.borradorGuiaIA && Array.isArray(estado.borradorGuiaIA.pasos) && estado.borradorGuiaIA.pasos[indice]) {
          estado.borradorGuiaIA.pasos[indice].consigna = textarea.value;
        }
      });
      li.appendChild(textarea);

      const retoVisual = String(paso.reto_visual || "").trim();
      if (retoVisual) {
        const cajaReto = document.createElement("div");
        cajaReto.className = "previa-reto-visual";
        const etReto = document.createElement("p");
        etReto.className = "previa-reto-etiqueta";
        etReto.textContent = "Apoyo visual";
        const txtReto = document.createElement("p");
        txtReto.className = "previa-reto-texto";
        txtReto.textContent = retoVisual;
        cajaReto.appendChild(etReto);
        cajaReto.appendChild(txtReto);
        li.appendChild(cajaReto);
      }

      const opciones = Array.isArray(paso.opciones_rapidas)
        ? paso.opciones_rapidas.filter((op) => String(op || "").trim())
        : [];
      if (opciones.length > 0) {
        const filaOp = document.createElement("div");
        filaOp.className = "previa-opciones-lista";
        opciones.forEach((op) => {
          const chip = document.createElement("span");
          chip.className = "previa-opcion-chip";
          chip.textContent = typeof op === "string" ? op : String(op.texto || op.label || "");
          filaOp.appendChild(chip);
        });
        li.appendChild(filaOp);
      }

      const pista = String(paso.pista || "").trim();
      if (pista) {
        const details = document.createElement("details");
        details.className = "previa-pista-details";
        const summary = document.createElement("summary");
        summary.textContent = "Ver pista oculta redactada por IA";
        const pPista = document.createElement("p");
        pPista.className = "previa-pista-texto";
        pPista.textContent = pista;
        details.appendChild(summary);
        details.appendChild(pPista);
        li.appendChild(details);
      }

      el["previa-lista-pasos"].appendChild(li);
    });

    el["vista-previa-guia"].hidden = false;
    el["vista-previa-guia"].scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function fijarOcupadoCreadorGuia(ocupado) {
    if (el["btn-previsualizar-guia"]) el["btn-previsualizar-guia"].disabled = ocupado;
    if (el["btn-guardar-guia"]) el["btn-guardar-guia"].disabled = ocupado;
    if (el["btn-limpiar-previa"]) el["btn-limpiar-previa"].disabled = ocupado;
  }

  async function manejarPrevisualizarGuia() {
    if (!esDocenteGoogle()) {
      actualizarPanelSesionProfe();
      return;
    }

    const idea_docente = el["guia-idea-docente"].value.trim();
    const ambito = el["guia-ambito"].value;
    const titulo = el["guia-titulo"].value.trim();

    if (idea_docente.length < 8) {
      mostrarEstadoSuave(
        el["profe-estado-crear"],
        "Cuéntale a Apolo qué quieres que practiquen tus estudiantes (al menos una frase breve).",
        true
      );
      el["guia-idea-docente"].focus();
      return;
    }

    fijarOcupadoCreadorGuia(true);
    mostrarEstadoSuave(el["profe-estado-crear"], "Apolo IA está redactando y ordenando los pasos…");

    try {
      const datos = await apiFetch("/api/guias/estructurar", {
        method: "POST",
        body: JSON.stringify({ idea_docente, ambito, titulo })
      });
      if (!datos || !datos.borrador || !Array.isArray(datos.borrador.pasos)) {
        throw new Error("La IA no devolvió pasos válidos. Intenta describir la actividad con un poco más de detalle.");
      }

      estado.borradorGuiaIA = {
        titulo: String(datos.borrador.titulo || titulo || "Nueva guía").trim(),
        icono: String(datos.borrador.icono || "🌟").trim() || "🌟",
        ambito: String(datos.borrador.ambito || ambito || "lenguaje"),
        descripcion_corta: String(datos.borrador.descripcion_corta || "").trim(),
        pasos: datos.borrador.pasos.map((p, i) => ({
          numero: Number(p.numero) || (i + 1),
          consigna: String(p.consigna || "").trim(),
          pista: String(p.pista || "").trim(),
          reto_visual: String(p.reto_visual || "").trim(),
          opciones_rapidas: Array.isArray(p.opciones_rapidas)
            ? p.opciones_rapidas.map((op) => (typeof op === "string" ? op : String((op && (op.texto || op.label)) || ""))).filter(Boolean)
            : []
        }))
      };

      renderizarVistaPreviaGuia(estado.borradorGuiaIA);
      mostrarEstadoSuave(
        el["profe-estado-crear"],
        "¡Vista previa lista! Revisa o edita cualquier consigna antes de publicar."
      );
      anunciar("Vista previa generada por la IA de Apolo.");
    } catch (error) {
      if (error && (error.status === 401 || error.status === 403)) {
        actualizarPanelSesionProfe();
        mostrarEstadoSuave(el["profe-estado-auth"], error.message, true);
      } else {
        mostrarEstadoSuave(el["profe-estado-crear"], error.message, true);
      }
    } finally {
      fijarOcupadoCreadorGuia(false);
    }
  }

  /* ==================== APROBACIÓN DOCENTE Y PANEL ADMIN ==================== */
  function fijarOcupadoPendienteDocente(ocupado) {
    if (el["btn-comprobar-aprobacion-docente"]) el["btn-comprobar-aprobacion-docente"].disabled = ocupado;
    if (el["btn-reenviar-solicitud-docente"]) el["btn-reenviar-solicitud-docente"].disabled = ocupado;
  }

  function formatearFechaSolicitud(valor) {
    if (!valor) return "";
    const fecha = new Date(valor);
    if (Number.isNaN(fecha.getTime())) return "";
    try {
      return fecha.toLocaleString("es", {
        dateStyle: "medium",
        timeStyle: "short"
      });
    } catch (_) {
      return "";
    }
  }

  function aplicarRespuestaEstadoDocente(datos) {
    if (!datos || typeof datos !== "object") return false;
    if (datos.token) {
      estado.token = datos.token;
      guardarStorage(CLAVE_TOKEN, estado.token);
    }
    if (datos.usuario) {
      estado.usuario = datos.usuario;
    } else if (datos.estado_docente && estado.usuario) {
      estado.usuario = { ...estado.usuario, estado_docente: datos.estado_docente };
    }
    actualizarCabeceraUsuario();
    return esDocenteGoogle(estado.usuario);
  }

  async function comprobarAprobacionDocente({ silencioso = false } = {}) {
    if (!estado.token) return false;
    if (!silencioso) {
      fijarOcupadoPendienteDocente(true);
      mostrarEstadoSuave(el["profe-estado-pendiente"], "Comprobando el estado de tu solicitud…");
    }

    try {
      let fbToken = await obtenerFirebaseIdTokenDocente({ silencioso: true });
      const cfg = estado.salud && estado.salud.firebase_publico;
      const firebaseHabilitado = Boolean(cfg && cfg.habilitado);
      if (
        !fbToken
        && !silencioso
        && firebaseHabilitado
        && estado.usuario
        && estado.usuario.metodo_auth === "firebase_oauth2"
      ) {
        fbToken = await obtenerFirebaseIdTokenDocente({ silencioso: false });
      }
      const datos = await apiFetch("/api/docentes/estado", {
        method: "POST",
        headers: fbToken ? { "X-Firebase-Id-Token": fbToken } : {}
      });
      const aprobado = aplicarRespuestaEstadoDocente(datos);

      if (aprobado) {
        mostrarEstadoSuave(el["profe-estado-pendiente"], "");
        mostrarAvisoAlegre("¡Tu acceso docente fue aprobado! Ya puedes crear guías.", 4500);
        anunciar("Tu acceso docente fue aprobado.");
        if (el["modal-profe"] && el["modal-profe"].open && el["guia-idea-docente"]) {
          el["guia-idea-docente"].focus({ preventScroll: true });
        }
        if (esDocenteAdmin()) {
          cargarSolicitudesDocentesAdmin();
        }
        return true;
      }

      if (!silencioso) {
        const estadoDoc = estadoDocenteActual(estado.usuario) || String((datos && datos.estado_docente) || "").toLowerCase();
        if (estadoDoc === "rechazado") {
          mostrarEstadoSuave(
            el["profe-estado-pendiente"],
            "Tu solicitud aún figura como no aprobada. Puedes agregar una nota y reenviarla si eres docente.",
            true
          );
        } else if (estadoDoc === "pendiente") {
          mostrarEstadoSuave(
            el["profe-estado-pendiente"],
            "Tu solicitud sigue en revisión por el creador de Apolo Educativo. Vuelve a comprobar en unos minutos."
          );
        } else {
          mostrarEstadoSuave(
            el["profe-estado-pendiente"],
            "Aún no hay una solicitud docente registrada. Agrega tu nota opcional y toca «Enviar nota / Reenviar solicitud»."
          );
        }
      }
      return false;
    } catch (error) {
      if (!silencioso) {
        mostrarEstadoSuave(
          el["profe-estado-pendiente"],
          (error && error.message) || "No pude comprobar el estado ahora. Intenta otra vez.",
          true
        );
      }
      return false;
    } finally {
      if (!silencioso) {
        fijarOcupadoPendienteDocente(false);
      }
    }
  }

  async function enviarOReenviarSolicitudDocente() {
    if (!estado.token) return;
    const nota = el["profe-nota-solicitud"]
      ? el["profe-nota-solicitud"].value.trim().slice(0, 240)
      : "";

    fijarOcupadoPendienteDocente(true);
    mostrarEstadoSuave(el["profe-estado-pendiente"], "Enviando tu solicitud al creador de Apolo Educativo…");

    try {
      const fbToken = await obtenerFirebaseIdTokenDocente({ silencioso: true });
      const datos = await apiFetch("/api/docentes/solicitar", {
        method: "POST",
        headers: fbToken ? { "X-Firebase-Id-Token": fbToken } : {},
        body: JSON.stringify({ nota })
      });
      const aprobado = aplicarRespuestaEstadoDocente(datos);

      if (aprobado) {
        mostrarEstadoSuave(el["profe-estado-pendiente"], "");
        mostrarAvisoAlegre("¡Tu acceso docente fue aprobado! Ya puedes crear guías.", 4500);
        anunciar("Tu acceso docente fue aprobado.");
        if (esDocenteAdmin()) {
          cargarSolicitudesDocentesAdmin();
        }
        return;
      }

      const mensaje = nota
        ? "Tu nota y solicitud fueron enviadas al creador de Apolo Educativo. Te avisaremos en cuanto sea revisada."
        : "Solicitud enviada al creador de Apolo Educativo para su revisión.";
      mostrarEstadoSuave(el["profe-estado-pendiente"], mensaje);
      anunciar(mensaje);
    } catch (error) {
      mostrarEstadoSuave(
        el["profe-estado-pendiente"],
        (error && error.message) || "No pude enviar tu solicitud en este momento. Intenta otra vez.",
        true
      );
      anunciar((error && error.message) || "No pude enviar tu solicitud.", true);
    } finally {
      fijarOcupadoPendienteDocente(false);
    }
  }

  function renderizarSolicitudesAdmin(solicitudes) {
    const lista = el["lista-solicitudes-docentes"];
    if (!lista) return;
    limpiarHijos(lista);

    if (!Array.isArray(solicitudes) || solicitudes.length === 0) {
      const vacio = document.createElement("li");
      vacio.className = "solicitud-docente-vacio";
      vacio.textContent = "No hay solicitudes de acceso docente por ahora.";
      lista.appendChild(vacio);
      return;
    }

    solicitudes.forEach((sol) => {
      const estadoSol = String(sol.estado || "pendiente").trim().toLowerCase();
      const item = document.createElement("li");
      item.className = "item-solicitud-docente";

      const cab = document.createElement("div");
      cab.className = "solicitud-docente-cabecera";

      const info = document.createElement("div");
      info.className = "solicitud-docente-info";

      const nombre = document.createElement("p");
      nombre.className = "solicitud-docente-nombre";
      nombre.textContent = String(sol.nombre || sol.email || "Docente solicitante").trim();

      const email = document.createElement("p");
      email.className = "solicitud-docente-email";
      email.textContent = String(sol.email || "").trim();

      info.appendChild(nombre);
      if (email.textContent) {
        info.appendChild(email);
      }

      const insignia = document.createElement("span");
      insignia.className = "insignia-estado-docente";
      if (estadoSol === "aprobado") {
        insignia.classList.add("es-aprobado");
        insignia.textContent = "✅ Aprobado";
      } else if (estadoSol === "rechazado") {
        insignia.classList.add("es-rechazado");
        insignia.textContent = "❌ Rechazado";
      } else {
        insignia.classList.add("es-pendiente");
        insignia.textContent = "⏳ Pendiente";
      }

      cab.appendChild(info);
      cab.appendChild(insignia);
      item.appendChild(cab);

      const notaTexto = String(sol.nota || "").trim();
      if (notaTexto) {
        const nota = document.createElement("p");
        nota.className = "solicitud-docente-nota";
        nota.textContent = `Nota: ${notaTexto}`;
        item.appendChild(nota);
      }

      const fechaTexto = formatearFechaSolicitud(sol.actualizado_en || sol.solicitado_en);
      if (fechaTexto) {
        const fecha = document.createElement("p");
        fecha.className = "solicitud-docente-fecha";
        fecha.textContent = fechaTexto;
        item.appendChild(fecha);
      }

      const acciones = document.createElement("div");
      acciones.className = "acciones-solicitud-docente";

      const btnAceptar = document.createElement("button");
      btnAceptar.type = "button";
      btnAceptar.className = "btn-admin-decision btn-admin-aprobar";
      btnAceptar.textContent = "✅ Aceptar";
      btnAceptar.disabled = estadoSol === "aprobado";

      const btnRechazar = document.createElement("button");
      btnRechazar.type = "button";
      btnRechazar.className = "btn-admin-decision btn-admin-rechazar";
      btnRechazar.textContent = "❌ Rechazar";
      btnRechazar.disabled = estadoSol === "rechazado";

      btnAceptar.addEventListener("click", () => {
        decidirSolicitudDocenteAdmin(sol, "aprobado", [btnAceptar, btnRechazar]);
      });
      btnRechazar.addEventListener("click", () => {
        decidirSolicitudDocenteAdmin(sol, "rechazado", [btnAceptar, btnRechazar]);
      });

      acciones.appendChild(btnAceptar);
      acciones.appendChild(btnRechazar);
      item.appendChild(acciones);

      lista.appendChild(item);
    });
  }

  async function cargarSolicitudesDocentesAdmin({ silencioso = false } = {}) {
    if (!esDocenteAdmin()) return;
    if (el["btn-recargar-solicitudes-admin"]) {
      el["btn-recargar-solicitudes-admin"].disabled = true;
    }
    if (!silencioso) {
      mostrarEstadoSuave(el["admin-estado-solicitudes"], "Cargando solicitudes de docentes…");
    }

    try {
      const firebaseIdToken = await obtenerFirebaseIdTokenDocente({ silencioso: true });
      const headers = firebaseIdToken ? { "X-Firebase-Id-Token": firebaseIdToken } : {};
      const datos = await apiFetch("/api/docentes/solicitudes", { headers });
      const solicitudes = (datos && Array.isArray(datos.solicitudes)) ? datos.solicitudes : [];
      renderizarSolicitudesAdmin(solicitudes);
      if (!silencioso) {
        mostrarEstadoSuave(el["admin-estado-solicitudes"], "");
      }
    } catch (error) {
      if (!silencioso) {
        mostrarEstadoSuave(
          el["admin-estado-solicitudes"],
          (error && error.message) || "No pude cargar las solicitudes en este momento.",
          true
        );
      }
    } finally {
      if (el["btn-recargar-solicitudes-admin"]) {
        el["btn-recargar-solicitudes-admin"].disabled = false;
      }
    }
  }

  async function decidirSolicitudDocenteAdmin(solicitud, decision, botonesItem = []) {
    if (!esDocenteAdmin() || !solicitud) return;
    const accionLabel = decision === "aprobado" ? "Aprobando" : "Rechazando";
    botonesItem.forEach((btn) => { if (btn) btn.disabled = true; });
    mostrarEstadoSuave(
      el["admin-estado-solicitudes"],
      `${accionLabel} solicitud de ${solicitud.nombre || solicitud.email || "docente"}…`
    );

    try {
      const fbToken = await obtenerFirebaseIdTokenDocente({ silencioso: false });
      const headers = fbToken ? { "X-Firebase-Id-Token": fbToken } : {};
      await apiFetch("/api/docentes/admin/decidir", {
        method: "POST",
        headers,
        body: JSON.stringify({
          uid: solicitud.uid || "",
          email: solicitud.email || "",
          nombre: solicitud.nombre || "",
          decision
        })
      });

      const okMsg = decision === "aprobado"
        ? `Solicitud aprobada: ${solicitud.email || solicitud.nombre || "docente"}.`
        : `Solicitud rechazada: ${solicitud.email || solicitud.nombre || "docente"}.`;
      mostrarEstadoSuave(el["admin-estado-solicitudes"], okMsg);
      anunciar(okMsg);
      await cargarSolicitudesDocentesAdmin({ silencioso: true });
    } catch (error) {
      mostrarEstadoSuave(
        el["admin-estado-solicitudes"],
        (error && error.message) || "No se pudo actualizar la solicitud.",
        true
      );
      anunciar((error && error.message) || "No se pudo actualizar la solicitud.", true);
      const estadoSol = String(solicitud.estado || "pendiente").toLowerCase();
      if (botonesItem[0]) botonesItem[0].disabled = estadoSol === "aprobado";
      if (botonesItem[1]) botonesItem[1].disabled = estadoSol === "rechazado";
    }
  }

  async function cerrarSesion() {
    detenerAudioApolo();
    detenerModoConversacionVoz("");

    if (estado.firebaseAuthInicializado && window.firebase && typeof window.firebase.auth === "function") {
      try {
        await window.firebase.auth().signOut();
      } catch (_) {}
    }

    estado.token = "";
    estado.usuario = null;
    estado.ultimaRespuesta = null;
    estado.chatMensajes = [];
    estado.guiaActivaId = "";
    estado.mochilaActual = null;
    guardarStorage(CLAVE_TOKEN, null);
    guardarStorage(CLAVE_FIREBASE_ID_TOKEN, null);
    limpiarVistaPreviaIA();

    if (el["modal-profe"] && el["modal-profe"].open) {
      el["modal-profe"].close();
    }
    if (el["modal-mochila"] && el["modal-mochila"].open) {
      el["modal-mochila"].close();
    }

    mostrarEstadoSuave(el["estado-bienvenida"], "");
    mostrarEstadoSuave(el["profe-estado-auth"], "");
    mostrarEstadoSuave(el["profe-estado-pendiente"], "");
    mostrarEstadoSuave(el["profe-estado-crear"], "");
    mostrarEstadoSuave(el["admin-estado-solicitudes"], "");
    if (el["profe-nota-solicitud"]) el["profe-nota-solicitud"].value = "";
    if (el["lista-solicitudes-docentes"]) limpiarHijos(el["lista-solicitudes-docentes"]);

    el["vista-estudio"].hidden = true;
    el["vista-bienvenida"].hidden = false;
    ocultarError();
    ocultarCelebracion();
    actualizarCabeceraUsuario();
    anunciar("Sesión cerrada");
  }

  function abrirModalProfe() {
    detenerModoConversacionVoz("");
    mostrarEstadoSuave(el["profe-estado-auth"], "");
    mostrarEstadoSuave(el["profe-estado-pendiente"], "");
    mostrarEstadoSuave(el["profe-estado-crear"], "");
    mostrarEstadoSuave(el["admin-estado-solicitudes"], "");
    actualizarPanelSesionProfe();
    if (!el["modal-profe"].open) {
      el["modal-profe"].showModal();
    }

    if (
      estado.token
      && estado.usuario
      && estado.usuario.metodo_auth === "firebase_oauth2"
      && !esDocenteGoogle(estado.usuario)
      && estadoDocenteActual(estado.usuario) === "pendiente"
    ) {
      comprobarAprobacionDocente({ silencioso: true });
    } else if (esDocenteAdmin()) {
      cargarSolicitudesDocentesAdmin();
    }
  }

  async function manejarCrearGuia(evento) {
    evento.preventDefault();
    if (!esDocenteGoogle()) {
      actualizarPanelSesionProfe();
      return;
    }

    const ambito = el["guia-ambito"].value;
    const tituloOpcional = el["guia-titulo"].value.trim();
    const idea_docente = el["guia-idea-docente"].value.trim();

    let payload = null;
    let mensajeCarga = "Apolo IA está creando y puliendo tu guía…";

    if (estado.borradorGuiaIA && Array.isArray(estado.borradorGuiaIA.pasos) && estado.borradorGuiaIA.pasos.length >= 1) {
      const tituloFinal = el["previa-titulo"].value.trim() || estado.borradorGuiaIA.titulo;
      const iconoFinal = el["previa-icono"].value.trim() || estado.borradorGuiaIA.icono || "🌟";
      const descripcionFinal = el["previa-descripcion"].value.trim() || estado.borradorGuiaIA.descripcion_corta;
      const pasosFinales = estado.borradorGuiaIA.pasos.map((p, i) => ({
        numero: i + 1,
        consigna: String(p.consigna || "").trim(),
        pista: String(p.pista || "").trim(),
        reto_visual: String(p.reto_visual || "").trim(),
        opciones_rapidas: Array.isArray(p.opciones_rapidas) ? p.opciones_rapidas : []
      }));

      if (!tituloFinal || !descripcionFinal || pasosFinales.some((p) => !p.consigna)) {
        mostrarEstadoSuave(
          el["profe-estado-crear"],
          "Revisa que el título, la descripción corta y todas las consignas estén completos.",
          true
        );
        return;
      }

      payload = {
        titulo: tituloFinal,
        icono: iconoFinal,
        ambito: estado.borradorGuiaIA.ambito || ambito,
        descripcion_corta: descripcionFinal,
        pasos: pasosFinales
      };
      mensajeCarga = "Publicando tu guía educativa…";
    } else {
      if (idea_docente.length < 8) {
        mostrarEstadoSuave(
          el["profe-estado-crear"],
          "Cuéntale a Apolo qué quieres que practiquen tus estudiantes (al menos una frase breve).",
          true
        );
        el["guia-idea-docente"].focus();
        return;
      }

      payload = {
        idea_docente,
        ambito,
        titulo: tituloOpcional
      };
    }

    fijarOcupadoCreadorGuia(true);
    mostrarEstadoSuave(el["profe-estado-crear"], mensajeCarga);

    try {
      const firebaseIdToken = await obtenerFirebaseIdTokenDocente();
      if (firebaseIdToken) {
        payload.firebase_id_token = firebaseIdToken;
      }
      const datos = await apiFetch("/api/guias", {
        method: "POST",
        headers: firebaseIdToken ? { "X-Firebase-Id-Token": firebaseIdToken } : {},
        body: JSON.stringify(payload)
      });
      await cargarGuias();
      el["form-crear-guia"].reset();
      limpiarVistaPreviaIA();
      mostrarEstadoSuave(el["profe-estado-crear"], "");
      el["modal-profe"].close();
      if (datos && datos.guia) {
        abrirModalCompartir(datos.guia);
      }
      anunciar("Guía creada con IA y lista para compartir.");
    } catch (error) {
      if (error && error.status === 401) {
        guardarStorage(CLAVE_FIREBASE_ID_TOKEN, null);
        actualizarPanelSesionProfe();
        mostrarEstadoSuave(el["profe-estado-crear"], error.message, true);
      } else if (error && error.status === 403) {
        actualizarPanelSesionProfe();
        mostrarEstadoSuave(el["profe-estado-auth"], error.message, true);
      } else {
        mostrarEstadoSuave(el["profe-estado-crear"], error.message, true);
      }
    } finally {
      fijarOcupadoCreadorGuia(false);
    }
  }

  /* ==================== EVENTOS Y FALLBACKS MODERNOS ==================== */
  function registrarFallbacksDialogo() {
    if (!("closedBy" in HTMLDialogElement.prototype)) {
      const fueraDelDialogo = (e, dialog) => {
        const r = dialog.getBoundingClientRect();
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      };
      document.querySelectorAll('dialog[closedby="any"]').forEach((dialog) => {
        let presionoFuera = false;
        dialog.addEventListener("pointerdown", (e) => {
          presionoFuera = fueraDelDialogo(e, dialog);
        });
        dialog.addEventListener("pointerup", (e) => {
          if (presionoFuera && fueraDelDialogo(e, dialog)) {
            dialog.close();
          }
        });
      });
    }

    document.querySelectorAll("dialog").forEach((dialog) => {
      dialog.addEventListener("close", () => {
        dialog.returnValue = "";
      });
    });
  }

  function registrarEventos() {
    escuchar(el["btn-tema"], "click", alternarTema);
    escuchar(el["btn-fuente"], "click", alternarFuenteGrande);
    escuchar(el["btn-voz-cabecera"], "click", alternarAutoVoz);

    escuchar(window, "storage", (e) => {
      if (e.key === CLAVE_TEMA) {
        aplicarTema(e.newValue === "oscuro" ? "oscuro" : "claro");
      }
    });

    /* Selector de apodo + nombre propio en Bienvenida */
    document.querySelectorAll(".btn-nombre").forEach((btn) => {
      escuchar(btn, "click", () => {
        document.querySelectorAll(".btn-nombre").forEach((otro) => otro.setAttribute("aria-pressed", "false"));
        btn.setAttribute("aria-pressed", "true");
        if (el["input-nombre-propio"]) {
          el["input-nombre-propio"].value = "";
        }
        estado.nombreElegido = btn.getAttribute("data-nombre") || "Explorador";
      });
    });

    escuchar(el["input-nombre-propio"], "input", () => {
      const valor = el["input-nombre-propio"].value.trim();
      if (valor) {
        document.querySelectorAll(".btn-nombre").forEach((otro) => otro.setAttribute("aria-pressed", "false"));
        estado.nombreElegido = valor;
      } else {
        const porDefecto = document.querySelector('.btn-nombre[data-nombre="Explorador"]');
        if (porDefecto) {
          porDefecto.setAttribute("aria-pressed", "true");
        }
        estado.nombreElegido = "Explorador";
      }
    });

    escuchar(el["input-nombre-propio"], "keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        entrarComoInvitado(obtenerNombreElegidoActual());
      }
    });

    escuchar(el["btn-entrar-nino"], "click", () => {
      entrarComoInvitado(obtenerNombreElegidoActual());
    });
    escuchar(el["form-restaurar-mochila"], "submit", (e) => {
      e.preventDefault();
      restaurarProgresoPorMochila(el["input-codigo-mochila"] ? el["input-codigo-mochila"].value : "", { desdeUrl: false });
    });
    escuchar(el["btn-bienvenida-google"], "click", () => {
      iniciarSesionGoogleFirebase(el["estado-bienvenida"], {
        abrirCreadorAlEntrar: true,
        rolSolicitado: "docente"
      });
    });

    escuchar(el["btn-modo-profe"], "click", abrirModalProfe);
    escuchar(el["btn-modo-profe-pie"], "click", abrirModalProfe);

    escuchar(el["btn-ver-medallas"], "click", () => {
      detenerModoConversacionVoz("");
      if (el["modal-medallas"]) el["modal-medallas"].showModal();
    });
    escuchar(el["btn-abrir-mochila"], "click", abrirModalMochila);
    escuchar(el["btn-medallas-a-mochila"], "click", () => {
      if (el["modal-medallas"] && el["modal-medallas"].open) {
        el["modal-medallas"].close();
      }
      abrirModalMochila();
    });
    escuchar(el["btn-vincular-google-nino"], "click", () => {
      iniciarSesionGoogleFirebase(el["mochila-estado-google"], {
        rolSolicitado: "nino",
        onExito: async () => {
          if (el["mochila-bloque-google"]) {
            el["mochila-bloque-google"].hidden = true;
          }
          mostrarAvisoAlegre("¡Listo! Tu cuenta de estudiante quedó vinculada con Google.", 4200);
          if (el["modal-mochila"] && el["modal-mochila"].open) {
            await cargarDatosMochila();
          }
        }
      });
    });

    escuchar(el["btn-tab-chat"], "click", () => mostrarVista("chat"));
    escuchar(el["btn-tab-mision"], "click", () => {
      if (!estado.ultimaRespuesta && estado.guias.length > 0) {
        const guiaDestino = (estado.guiaActivaId && obtenerGuiaPorId(estado.guiaActivaId))
          ? estado.guiaActivaId
          : estado.guias[0].id;
        iniciarGuia(guiaDestino);
      } else {
        mostrarVista("mision");
      }
    });
    escuchar(el["btn-tab-guias"], "click", () => mostrarVista("guias"));
    escuchar(el["btn-cambiar-guia"], "click", () => mostrarVista("guias"));

    escuchar(el["btn-reiniciar-guia"], "click", reiniciarGuiaActual);
    escuchar(el["btn-cerrar-celebracion"], "click", ocultarCelebracion);
    escuchar(el["btn-cerrar-error"], "click", ocultarError);

    /* Controles de Chat con Apolo */
    document.querySelectorAll(".chip-inicio-chat").forEach((chip) => {
      escuchar(chip, "click", () => {
        const prompt = chip.getAttribute("data-prompt") || chip.textContent.trim();
        if (!prompt || estado.ocupado) return;
        detenerModoConversacionVoz("");
        enviarMensajeChat({ mensaje: prompt, modo: "chat" });
      });
    });

    escuchar(el["btn-nuevo-chat"], "click", () => {
      detenerAudioApolo();
      detenerModoConversacionVoz("");
      ocultarError();
      estado.chatMensajes = [];
      renderizarHiloChat();
      anunciar("Conversación nueva lista");
    });

    escuchar(el["input-chat"], "input", autoAjustarInputChat);
    escuchar(el["input-chat"], "keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        const mensaje = el["input-chat"].value.trim();
        if (!mensaje || estado.ocupado) return;
        detenerModoConversacionVoz("");
        el["input-chat"].value = "";
        autoAjustarInputChat();
        enviarMensajeChat({ mensaje, modo: "chat" });
      }
    });

    escuchar(el["form-chat"], "submit", (e) => {
      e.preventDefault();
      if (!el["input-chat"]) return;
      const mensaje = el["input-chat"].value.trim();
      if (!mensaje || estado.ocupado) return;
      detenerModoConversacionVoz("");
      el["input-chat"].value = "";
      autoAjustarInputChat();
      enviarMensajeChat({ mensaje, modo: "chat" });
    });

    escuchar(el["btn-chat-microfono"], "click", () => alternarMicrofono("chat"));
    escuchar(el["btn-chat-enviar-voz"], "click", () => enviarGrabacionAhora("chat"));
    escuchar(el["btn-chat-cancelar-mic"], "click", () => {
      detenerModoConversacionVoz("Micrófono apagado.");
      anunciar("Micrófono cancelado.");
    });

    /* Controles de Guía paso a paso */
    escuchar(el["btn-escuchar-apolo"], "click", () => {
      const texto = (estado.ultimaRespuesta && estado.ultimaRespuesta.texto_voz)
        || (el["mensaje-apolo"] ? el["mensaje-apolo"].textContent : "");
      hablar(texto, el["btn-escuchar-apolo"]);
    });

    escuchar(el["btn-toggle-pista-guia"], "click", () => {
      if (!el["caja-reto-visual"] || !el["btn-toggle-pista-guia"] || !el["texto-toggle-pista-guia"]) return;
      const abrir = el["caja-reto-visual"].hidden;
      el["caja-reto-visual"].hidden = !abrir;
      el["btn-toggle-pista-guia"].setAttribute("aria-expanded", String(abrir));
      el["texto-toggle-pista-guia"].textContent = abrir ? "Ocultar pista visual" : "Ver pista visual";
    });

    escuchar(el["btn-auto-voz"], "click", alternarAutoVoz);
    escuchar(el["btn-ritmo-voz"], "click", alternarRitmoVoz);
    escuchar(el["btn-ritmo-chat"], "click", alternarRitmoVoz);
    escuchar(el["btn-hablar"], "click", () => alternarMicrofono("guia"));
    escuchar(el["btn-guia-enviar-voz"], "click", () => enviarGrabacionAhora("guia"));
    escuchar(el["btn-guia-cancelar-mic"], "click", () => {
      detenerModoConversacionVoz("Micrófono apagado.");
      anunciar("Micrófono cancelado.");
    });
    escuchar(el["form-respuesta-guia"], "submit", (e) => {
      e.preventDefault();
      if (!el["input-respuesta-guia"]) return;
      const respuesta = el["input-respuesta-guia"].value.trim();
      if (!respuesta || estado.ocupado) return;
      detenerModoConversacionVoz("");
      el["input-respuesta-guia"].value = "";
      if (el["texto-transcripcion"]) {
        el["texto-transcripcion"].textContent = `Escribiste: «${respuesta}»`;
        el["texto-transcripcion"].hidden = false;
      }
      enviarMensajeChat({ mensaje: respuesta, accion_boton: null, modo: "guia" });
    });

    if ("CommandEvent" in window) {
      escuchar(document, "command", (evento) => {
        if (evento.command === "--copy") {
          copiarDesdeComando(evento.source, evento.target);
        }
      }, true);
    } else {
      escuchar(document, "click", (evento) => {
        if (evento.defaultPrevented) return;
        const boton = evento.target.closest('button[command="--copy"]');
        if (!boton) return;
        const objetivo = document.getElementById(boton.getAttribute("commandfor"));
        if (objetivo) {
          copiarDesdeComando(boton, objetivo);
        }
      });
    }

    escuchar(el["btn-google-oauth"], "click", () => {
      iniciarSesionGoogleFirebase(el["profe-estado-auth"], {
        abrirCreadorAlEntrar: false,
        irAChatAlEntrar: false,
        rolSolicitado: "docente"
      });
    });
    escuchar(el["btn-cerrar-sesion"], "click", cerrarSesion);
    escuchar(el["btn-cerrar-sesion-estudiante"], "click", cerrarSesion);
    escuchar(el["btn-cerrar-sesion-pendiente"], "click", cerrarSesion);
    escuchar(el["btn-comprobar-aprobacion-docente"], "click", () => {
      comprobarAprobacionDocente({ silencioso: false });
    });
    escuchar(el["btn-reenviar-solicitud-docente"], "click", enviarOReenviarSolicitudDocente);
    escuchar(el["btn-recargar-solicitudes-admin"], "click", () => {
      cargarSolicitudesDocentesAdmin({ silencioso: false });
    });

    escuchar(el["btn-previsualizar-guia"], "click", manejarPrevisualizarGuia);
    escuchar(el["btn-limpiar-previa"], "click", () => {
      limpiarVistaPreviaIA();
      mostrarEstadoSuave(el["profe-estado-crear"], "");
    });
    escuchar(el["guia-idea-docente"], "input", () => {
      if (estado.borradorGuiaIA) {
        limpiarVistaPreviaIA();
        mostrarEstadoSuave(el["profe-estado-crear"], "");
      }
    });
    escuchar(el["guia-ambito"], "change", () => {
      if (estado.borradorGuiaIA) {
        limpiarVistaPreviaIA();
        mostrarEstadoSuave(el["profe-estado-crear"], "");
      }
    });

    escuchar(el["form-crear-guia"], "submit", manejarCrearGuia);

    escuchar(window, "beforeinstallprompt", (evento) => {
      evento.preventDefault();
      estado.eventoInstalacionPwa = evento;
      if (el["btn-instalar-pwa"]) el["btn-instalar-pwa"].hidden = false;
    });

    escuchar(el["btn-instalar-pwa"], "click", async () => {
      if (!estado.eventoInstalacionPwa) return;
      estado.eventoInstalacionPwa.prompt();
      try {
        await estado.eventoInstalacionPwa.userChoice;
      } catch (_) {}
      estado.eventoInstalacionPwa = null;
      if (el["btn-instalar-pwa"]) el["btn-instalar-pwa"].hidden = true;
    });

    registrarFallbacksDialogo();
  }

  function registrarServiceWorker() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker
        .register("/sw.js", { updateViaCache: "none" })
        .then((reg) => {
          if (reg && typeof reg.update === "function") {
            reg.update().catch(() => {});
          }
        })
        .catch(() => {});
    }
  }

  /* ==================== ARRANQUE EN PARALELO (SIN CASCADA) ==================== */
  async function iniciar() {
    mapearElementos();
    aplicarTema(document.documentElement.dataset.tema === "oscuro" ? "oscuro" : "claro");
    aplicarFuenteGrande(leerPref(CLAVE_FUENTE) === "1");
    aplicarEstadoAutoVoz(leerPref(CLAVE_AUTO_VOZ) !== "0");
    aplicarRitmoVoz(leerPref(CLAVE_RITMO_VOZ) === "lento");
    registrarEventos();
    registrarServiceWorker();
    renderizarHiloChat();

    const promesaSalud = cargarSalud();

    /* Auto-entrada 0 clics cuando viene un enlace mágico ?pase=... desde la PC */
    if (estado.paseMochilaUrl) {
      const paseRecibido = estado.paseMochilaUrl;
      estado.paseMochilaUrl = "";
      limpiarParametroPaseUrl();
      await promesaSalud;
      const restaurado = await restaurarProgresoPorMochila(paseRecibido, { desdeUrl: true });
      if (restaurado) {
        return;
      }
    }

    const tg = window.Telegram && window.Telegram.WebApp;
    if (tg && tg.initData) {
      try {
        tg.ready();
        if (typeof tg.expand === "function") tg.expand();
        mostrarEstadoSuave(el["estado-bienvenida"], "Conectando tu sesión de Telegram…");
        await Promise.all([
          promesaSalud,
          autenticarOAuth({ telegram_init_data: tg.initData })
        ]);
        mostrarEstadoSuave(el["estado-bienvenida"], "");
        await abrirDestinoInicialTrasLogin();
        return;
      } catch (_) {
        mostrarEstadoSuave(el["estado-bienvenida"], "");
      }
    }

    const tokenGuardado = leerStorage(CLAVE_TOKEN);
    if (tokenGuardado) {
      estado.token = tokenGuardado;
      await Promise.all([
        promesaSalud,
        cargarGuias().catch(() => {}),
        cargarProgreso()
      ]);
      if (estado.usuario) {
        estado.ocupado = false;
        el["vista-bienvenida"].hidden = true;
        el["vista-estudio"].hidden = false;
        await abrirDestinoInicialTrasLogin();
        return;
      }
      estado.token = "";
      guardarStorage(CLAVE_TOKEN, null);
    }

    await Promise.all([
      promesaSalud,
      cargarGuias().catch(() => {})
    ]);
  }

  document.addEventListener("DOMContentLoaded", iniciar);
})();
