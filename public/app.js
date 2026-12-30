/* =====================================================================
   Apolo Educativo — Cliente PWA accesible y de voz (Cero Teclado)
   Este archivo es únicamente capa visual y de interacción por voz.
   Toda la lógica pedagógica vive en el servidor detrás de /api/*.
   ===================================================================== */

(() => {
  "use strict";

  const CLAVE_TOKEN = "apolo-jwt-sesion";
  const CLAVE_ESQUEMA = "apolo-esquema";
  const CLAVE_FUENTE = "apolo-fuente-grande";
  const CLAVE_AUTO_VOZ = "apolo-auto-voz";

  const BOTONES_RESPALDO = [
    { id: "confirmar_paso", texto: "Ya hice este paso", icono: "✅" },
    { id: "necesito_pista", texto: "Dame otra pista", icono: "💡" },
    { id: "repetir_mas_simple", texto: "Explícalo más sencillo", icono: "🐢" }
  ];

  const estado = {
    token: "",
    usuario: null,
    salud: null,
    guias: [],
    guiaActivaId: "",
    guiaCompartidaUrl: new URLSearchParams(window.location.search).get("guia") || "",
    nombreElegido: "Explorador",
    progreso: {
      estrellas: 0,
      medallas: [],
      guia_activa: "",
      paso_actual: 1,
      total_pasos: 4,
      esperando_confirmacion: false
    },
    historial: [],
    ultimaRespuesta: null,
    ocupado: false,
    autoVoz: true,
    grabando: false,
    mediaRecorder: null,
    streamAudio: null,
    fragmentosAudio: [],
    reconocimientoVoz: null,
    eventoInstalacionPwa: null,
    ultimoMensajeCopia: "",
    temporizadoresCopia: new WeakMap(),
    firebaseAuthInicializado: false
  };

  const el = {};

  function $(id) {
    return document.getElementById(id);
  }

  function mapearElementos() {
    [
      "anunciador-polite", "anunciador-alerta", "etiqueta-usuario",
      "resumen-logros", "contador-estrellas", "contador-medallas", "btn-ver-medallas",
      "btn-tema", "btn-fuente", "btn-modo-profe",
      "vista-bienvenida", "banner-guia-compartida", "texto-guia-compartida",
      "btn-entrar-nino", "estado-bienvenida", "btn-abrir-profe-bienvenida",
      "vista-estudio", "btn-tab-mision", "btn-tab-guias", "btn-instalar-pwa",
      "panel-mision", "banner-celebracion", "texto-celebracion", "btn-cerrar-celebracion",
      "icono-mision-activa", "titulo-mision-activa", "etiqueta-paso", "btn-reiniciar-guia",
      "barra-progreso", "lista-pasos-puntos", "estado-pensando",
      "mensaje-apolo", "btn-escuchar-apolo", "btn-auto-voz", "texto-auto-voz",
      "caja-reto-visual", "texto-reto-visual",
      "bloque-opciones-rapidas", "contenedor-opciones-rapidas",
      "bloque-botones-sugeridos", "contenedor-botones-sugeridos",
      "btn-hablar", "icono-microfono", "texto-microfono", "estado-microfono", "texto-transcripcion",
      "form-teclado", "input-mensaje", "btn-enviar-texto",
      "caja-error", "texto-error", "btn-cerrar-error",
      "acordeon-historial", "lista-historial",
      "panel-guias", "rejilla-guias",
      "modal-medallas", "modal-total-estrellas", "lista-medallas",
      "modal-compartir", "compartir-descripcion", "input-enlace-compartir",
      "btn-copiar-enlace", "enlace-whatsapp", "enlace-telegram", "btn-compartir-nativo",
      "modal-profe", "profe-paso-auth", "profe-estado-auth", "btn-google-oauth", "btn-profe-rapido",
      "form-crear-guia", "profe-nombre-sesion", "guia-titulo", "guia-icono", "guia-ambito",
      "guia-descripcion", "guia-pasos", "profe-estado-crear", "btn-guardar-guia"
    ].forEach((id) => {
      el[id] = $(id);
    });
  }

  /* ==================== UTILIDADES ACCESIBLES ==================== */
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

  function actualizarEstadoPensando(activo, texto = "Apolo está pensando tu siguiente pista...") {
    estado.ocupado = activo;
    el["estado-pensando"].hidden = !activo;
    const spanTexto = el["estado-pensando"].querySelector("span:last-child");
    if (spanTexto) spanTexto.textContent = texto;

    // Deshabilitar controles para evitar envíos duplicados
    el["btn-hablar"].disabled = activo && !estado.grabando;
    el["btn-enviar-texto"].disabled = activo;
    el["btn-reiniciar-guia"].disabled = activo;
    document.querySelectorAll(".btn-accion-sugerida, .btn-opcion-rapida").forEach((btn) => {
      btn.disabled = activo;
    });

    if (activo) {
      anunciar(texto);
    }
  }

  /* ==================== TEMA Y FUENTE GRANDE ==================== */
  function obtenerEsquemaActual() {
    const meta = document.querySelector('meta[name="color-scheme"]');
    const contenido = meta ? meta.content : "light dark";
    if (contenido === "dark" || contenido === "light") return contenido;
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }

  function alternarTema() {
    const actual = obtenerEsquemaActual();
    const objetivo = actual === "dark" ? "light" : "dark";
    const sistemaOscuro = window.matchMedia("(prefers-color-scheme: dark)").matches;
    const esquemaSistema = sistemaOscuro ? "dark" : "light";
    const meta = document.querySelector('meta[name="color-scheme"]');

    if (objetivo === esquemaSistema) {
      guardarPref(CLAVE_ESQUEMA, null);
      if (meta) meta.content = "light dark";
    } else {
      guardarPref(CLAVE_ESQUEMA, objetivo);
      if (meta) meta.content = objetivo;
    }

    anunciar(objetivo === "dark" ? "Modo calma oscuro activado" : "Modo claro activado");
  }

  function aplicarFuenteGrande(activa) {
    document.documentElement.classList.toggle("fuente-grande", activa);
    el["btn-fuente"].setAttribute("aria-pressed", String(activa));
  }

  function alternarFuenteGrande() {
    const activa = !document.documentElement.classList.contains("fuente-grande");
    aplicarFuenteGrande(activa);
    guardarPref(CLAVE_FUENTE, activa ? "1" : null);
    anunciar(activa ? "Fuente grande activada" : "Tamaño de letra normal");
  }

  /* ==================== VOZ DE APOLO (TTS) ==================== */
  function elegirVozEspanol() {
    if (!("speechSynthesis" in window)) return null;
    const voces = window.speechSynthesis.getVoices() || [];
    return (
      voces.find((v) => v.lang && v.lang.toLowerCase().startsWith("es-mx")) ||
      voces.find((v) => v.lang && v.lang.toLowerCase().startsWith("es-es")) ||
      voces.find((v) => v.lang && v.lang.toLowerCase().startsWith("es")) ||
      null
    );
  }

  function hablar(texto) {
    if (!texto || !("speechSynthesis" in window)) return;
    try {
      window.speechSynthesis.cancel();
      const locucion = new SpeechSynthesisUtterance(texto);
      locucion.lang = "es-MX";
      locucion.rate = 0.92;
      locucion.pitch = 1.0;
      const voz = elegirVozEspanol();
      if (voz) {
        locucion.voice = voz;
        locucion.lang = voz.lang;
      }
      window.speechSynthesis.speak(locucion);
    } catch (_) {}
  }

  function aplicarEstadoAutoVoz(activa) {
    estado.autoVoz = activa;
    el["btn-auto-voz"].setAttribute("aria-pressed", String(activa));
    el["texto-auto-voz"].textContent = activa ? "Lectura automática: Sí" : "Lectura automática: No";
  }

  /* ==================== CLIENTE HTTP HACIA /api/* ==================== */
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
      const detalle = (datos && (datos.error || datos.mensaje || datos.detail))
        ? String(datos.error || datos.mensaje || datos.detail)
        : "No pude conectar con Apolo en este momento. Inténtalo de nuevo.";
      throw new Error(detalle);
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
    const paso = guia.pasos[indice];
    return paso || null;
  }

  function actualizarCabeceraUsuario() {
    if (estado.usuario) {
      const nombre = estado.usuario.nombre || "Explorador";
      el["etiqueta-usuario"].textContent = `Hola, ${nombre}`;
      el["resumen-logros"].hidden = false;
      el["profe-nombre-sesion"].textContent = nombre;
    } else {
      el["etiqueta-usuario"].textContent = "Tu espacio tranquilo para aprender";
      el["resumen-logros"].hidden = true;
    }
  }

  function actualizarLogros(progreso) {
    if (!progreso) return;
    estado.progreso = { ...estado.progreso, ...progreso };
    const estrellas = Number(estado.progreso.estrellas || 0);
    const medallas = Array.isArray(estado.progreso.medallas) ? estado.progreso.medallas : [];

    el["contador-estrellas"].textContent = String(estrellas);
    el["contador-medallas"].textContent = String(medallas.length);
    el["modal-total-estrellas"].textContent = String(estrellas);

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
      li.className = "paso-punto";
      if (i < actual) {
        li.classList.add("completado");
        li.textContent = `⭐ ${i}`;
      } else if (i === actual) {
        li.classList.add("activo");
        li.textContent = `Paso ${i}`;
      } else {
        li.textContent = String(i);
      }
      el["lista-pasos-puntos"].appendChild(li);
    }
  }

  function renderizarBotonesSugeridos(botones) {
    const lista = (Array.isArray(botones) && botones.length > 0) ? botones : BOTONES_RESPALDO;
    limpiarHijos(el["contenedor-botones-sugeridos"]);

    lista.forEach((btnInfo) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn-accion-sugerida";
      btn.disabled = estado.ocupado;

      const icono = document.createElement("span");
      icono.className = "btn-accion-icono";
      icono.setAttribute("aria-hidden", "true");
      icono.textContent = btnInfo.icono || "👉";

      const texto = document.createElement("span");
      texto.textContent = btnInfo.texto || "Continuar";

      btn.appendChild(icono);
      btn.appendChild(texto);
      btn.addEventListener("click", () => {
        enviarMensajeChat({
          mensaje: btnInfo.texto || "Continuar",
          accion_boton: btnInfo.id || null
        });
      });
      el["contenedor-botones-sugeridos"].appendChild(btn);
    });
  }

  function renderizarOpcionesRapidas(guia, pasoActual) {
    const pasoObj = obtenerPasoObjeto(guia, pasoActual);
    const opciones = (pasoObj && typeof pasoObj === "object" && Array.isArray(pasoObj.opciones_rapidas))
      ? pasoObj.opciones_rapidas
      : [];

    limpiarHijos(el["contenedor-opciones-rapidas"]);
    if (opciones.length === 0) {
      el["bloque-opciones-rapidas"].hidden = true;
      return;
    }

    el["bloque-opciones-rapidas"].hidden = false;
    opciones.forEach((opcion) => {
      const etiqueta = typeof opcion === "string" ? opcion : (opcion.texto || opcion.label || "");
      if (!etiqueta) return;
      const icono = (typeof opcion === "object" && opcion.icono) ? `${opcion.icono} ` : "";

      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "btn-opcion-rapida";
      chip.disabled = estado.ocupado;
      chip.textContent = `${icono}${etiqueta}`;
      chip.addEventListener("click", () => {
        enviarMensajeChat({ mensaje: etiqueta, accion_boton: "opcion_rapida" });
      });
      el["contenedor-opciones-rapidas"].appendChild(chip);
    });
  }

  function renderizarRespuestaApolo(respuesta, leerAutomaticamente = true) {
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

    const textoCorto = respuesta.mensaje_corto || "Estoy aquí para ayudarte paso a paso.";
    el["mensaje-apolo"].textContent = textoCorto;

    const reto = (respuesta.reto_visual || "").trim();
    if (reto) {
      el["texto-reto-visual"].textContent = reto;
      el["caja-reto-visual"].hidden = false;
    } else {
      el["caja-reto-visual"].hidden = true;
    }

    renderizarOpcionesRapidas(guia, pasoActual);
    renderizarBotonesSugeridos(respuesta.botones_sugeridos);

    // Celebración suave cuando gana estrella
    if (respuesta.gana_estrella) {
      const logro = respuesta.mensaje_logro || "¡Muy bien hecho! Seguimos avanzando con calma.";
      el["texto-celebracion"].textContent = logro;
      el["banner-celebracion"].hidden = false;
      anunciar(`¡Ganaste una estrella! ${logro}`);
    }

    if (leerAutomaticamente && estado.autoVoz) {
      hablar(respuesta.texto_voz || textoCorto);
    }
  }

  function renderizarHistorial() {
    limpiarHijos(el["lista-historial"]);
    if (!Array.isArray(estado.historial) || estado.historial.length === 0) {
      const p = document.createElement("p");
      p.className = "texto-ayuda";
      p.textContent = "Aún no hay mensajes anteriores en esta sesión.";
      el["lista-historial"].appendChild(p);
      return;
    }

    estado.historial.forEach((entrada) => {
      const rolRaw = String(entrada.rol || entrada.role || entrada.emisor || "apolo").toLowerCase();
      const esUsuario = rolRaw.includes("user") || rolRaw.includes("usuario") || rolRaw.includes("nino") || rolRaw.includes("estudiante");
      const texto = entrada.texto || entrada.mensaje || entrada.contenido || entrada.mensaje_corto || "";
      if (!texto) return;

      const caja = document.createElement("div");
      caja.className = `item-historial ${esUsuario ? "usuario" : "apolo"}`;

      const autor = document.createElement("p");
      autor.className = "item-historial-autor";
      autor.textContent = esUsuario ? "Tú" : "Apolo";

      const cuerpo = document.createElement("p");
      cuerpo.className = "item-historial-texto";
      cuerpo.textContent = texto;

      caja.appendChild(autor);
      caja.appendChild(cuerpo);
      el["lista-historial"].appendChild(caja);
    });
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
      const card = document.createElement("article");
      card.className = "tarjeta-guia";
      if (guia.id === estado.guiaActivaId) {
        card.classList.add("activa");
      }

      const top = document.createElement("div");
      top.className = "guia-top";

      const icono = document.createElement("span");
      icono.className = "guia-icono-grande";
      icono.setAttribute("aria-hidden", "true");
      icono.textContent = guia.icono || "📘";

      const titulo = document.createElement("h3");
      titulo.className = "guia-titulo";
      titulo.textContent = guia.titulo || "Guía educativa";

      top.appendChild(icono);
      top.appendChild(titulo);

      const meta = document.createElement("div");
      meta.className = "guia-meta";
      if (guia.ambito) {
        const tag = document.createElement("span");
        tag.className = "etiqueta-guia";
        tag.textContent = guia.ambito;
        meta.appendChild(tag);
      }
      if (guia.nivel_neuro) {
        const tagNivel = document.createElement("span");
        tagNivel.className = "etiqueta-guia";
        tagNivel.textContent = guia.nivel_neuro;
        meta.appendChild(tagNivel);
      }
      if (Array.isArray(guia.pasos)) {
        const tagPasos = document.createElement("span");
        tagPasos.className = "etiqueta-guia";
        tagPasos.textContent = `${guia.pasos.length} pasos`;
        meta.appendChild(tagPasos);
      }

      const desc = document.createElement("p");
      desc.className = "guia-desc";
      desc.textContent = guia.descripcion_corta || "Aprende paso a paso con calma y apoyo visual.";

      const acciones = document.createElement("div");
      acciones.className = "guia-acciones";

      const btnEmpezar = document.createElement("button");
      btnEmpezar.type = "button";
      btnEmpezar.className = "btn-primario btn-tactil";
      btnEmpezar.textContent = "🚀 Empezar Misión";
      btnEmpezar.addEventListener("click", () => {
        iniciarGuia(guia.id);
      });

      const btnCompartir = document.createElement("button");
      btnCompartir.type = "button";
      btnCompartir.className = "btn-secundario btn-tactil";
      btnCompartir.textContent = "🔗 Compartir Guía en Redes";
      btnCompartir.addEventListener("click", () => {
        abrirModalCompartir(guia);
      });

      acciones.appendChild(btnEmpezar);
      acciones.appendChild(btnCompartir);

      card.appendChild(top);
      card.appendChild(meta);
      card.appendChild(desc);
      card.appendChild(acciones);
      el["rejilla-guias"].appendChild(card);
    });
  }

  function mostrarVista(vista) {
    const enMision = vista === "mision";
    el["panel-mision"].hidden = !enMision;
    el["panel-guias"].hidden = enMision;
    el["btn-tab-mision"].setAttribute("aria-current", enMision ? "page" : "false");
    el["btn-tab-guias"].setAttribute("aria-current", enMision ? "false" : "page");
    if (enMision) {
      el["titulo-mision-activa"].focus({ preventScroll: false });
    } else {
      renderizarGuias();
    }
  }

  /* ==================== FLUJO DE API Y SESIÓN ==================== */
  async function cargarSalud() {
    try {
      const datos = await apiFetch("/api/salud");
      estado.salud = datos;
      if (datos && datos.firebase_publico && datos.firebase_publico.habilitado) {
        el["btn-google-oauth"].hidden = false;
      }
    } catch (_) {
      // Mantenemos defaults seguros si /api/salud aún no responde
    }
  }

  async function cargarGuias() {
    const datos = await apiFetch("/api/guias");
    estado.guias = (datos && Array.isArray(datos.guias)) ? datos.guias : [];

    if (estado.guiaCompartidaUrl) {
      const guiaLink = obtenerGuiaPorId(estado.guiaCompartidaUrl);
      if (guiaLink) {
        el["texto-guia-compartida"].textContent = `Misión lista: ${guiaLink.icono || "🎯"} ${guiaLink.titulo}`;
        el["banner-guia-compartida"].hidden = false;
      }
    }

    renderizarGuias();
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
      if (Array.isArray(datos.historial)) {
        estado.historial = datos.historial;
        renderizarHistorial();
      }
    } catch (_) {}
  }

  function completarInicioSesion(datos) {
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
    document.title = "Misión actual | Apolo Educativo";
  }

  async function entrarComoInvitado(nombre) {
    el["btn-entrar-nino"].disabled = true;
    el["estado-bienvenida"].textContent = "Preparando tu espacio tranquilo...";
    try {
      const datos = await apiFetch("/api/auth/invitado", {
        method: "POST",
        body: JSON.stringify({ nombre: nombre || "Explorador" })
      });
      completarInicioSesion(datos);
      await cargarGuias();
      await cargarProgreso();

      const guiaInicial = estado.guiaCompartidaUrl && obtenerGuiaPorId(estado.guiaCompartidaUrl)
        ? estado.guiaCompartidaUrl
        : (estado.guiaActivaId || (estado.guias[0] && estado.guias[0].id) || "");

      if (guiaInicial) {
        await iniciarGuia(guiaInicial);
      } else {
        mostrarVista("guias");
      }
    } catch (error) {
      el["estado-bienvenida"].textContent = error.message;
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
    await cargarGuias();
    await cargarProgreso();
    return datos;
  }

  async function iniciarGuia(guiaId) {
    const guia = obtenerGuiaPorId(guiaId);
    estado.guiaActivaId = guiaId;
    el["banner-celebracion"].hidden = true;
    ocultarError();

    if (guia) {
      el["icono-mision-activa"].textContent = guia.icono || "🌟";
      el["titulo-mision-activa"].textContent = guia.titulo || "Tu misión con Apolo";
      document.title = `${guia.titulo} | Apolo Educativo`;
    }

    mostrarVista("mision");
    await enviarMensajeChat({
      mensaje: guia ? `Quiero empezar la guía: ${guia.titulo}` : "Quiero empezar esta misión",
      accion_boton: "iniciar_guia",
      guia_id: guiaId
    });
  }

  async function enviarMensajeChat({ mensaje, accion_boton = null, guia_id = null }) {
    if (estado.ocupado) return;
    const texto = String(mensaje || "").trim();
    if (!texto && !accion_boton) return;

    ocultarError();
    actualizarEstadoPensando(true, "Apolo está pensando tu siguiente pista...");

    if (texto) {
      estado.historial.push({ rol: "usuario", texto });
      renderizarHistorial();
    }

    try {
      const datos = await apiFetch("/api/chat", {
        method: "POST",
        body: JSON.stringify({
          mensaje: texto,
          accion_boton,
          guia_id: guia_id || estado.guiaActivaId || null,
          via: "pwa"
        })
      });

      if (datos.progreso) {
        actualizarLogros(datos.progreso);
      }

      if (datos.respuesta) {
        estado.historial.push({
          rol: "apolo",
          texto: datos.respuesta.mensaje_corto || ""
        });
        renderizarHistorial();
        renderizarRespuestaApolo(datos.respuesta, true);
      }
    } catch (error) {
      mostrarError(error.message);
    } finally {
      actualizarEstadoPensando(false);
    }
  }

  async function reiniciarGuiaActual() {
    if (estado.ocupado) return;
    ocultarError();
    el["banner-celebracion"].hidden = true;
    actualizarEstadoPensando(true, "Reiniciando tu misión desde el paso 1...");

    try {
      const datos = await apiFetch("/api/progreso/reiniciar", {
        method: "POST",
        body: JSON.stringify({ guia_id: estado.guiaActivaId || null })
      });
      if (datos && datos.progreso) {
        actualizarLogros(datos.progreso);
      }
      estado.historial = [];
      renderizarHistorial();
    } catch (error) {
      mostrarError(error.message);
      actualizarEstadoPensando(false);
      return;
    }

    actualizarEstadoPensando(false);
    if (estado.guiaActivaId) {
      await iniciarGuia(estado.guiaActivaId);
    }
  }

  /* ==================== VOZ DEL USUARIO (MediaRecorder + Fallback) ==================== */
  function detenerPistasAudio() {
    if (estado.streamAudio) {
      estado.streamAudio.getTracks().forEach((track) => track.stop());
      estado.streamAudio = null;
    }
  }

  function actualizarUiMicrofono(grabando, textoEstado) {
    estado.grabando = grabando;
    el["btn-hablar"].setAttribute("aria-pressed", String(grabando));
    el["icono-microfono"].textContent = grabando ? "⏹️" : "🎤";
    el["texto-microfono"].textContent = grabando
      ? "Te escucho... Toca otra vez para enviar"
      : "Toca para hablar con Apolo";
    if (textoEstado) {
      el["estado-microfono"].textContent = textoEstado;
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

  async function enviarAudioVoz(blobAudio) {
    if (!blobAudio || blobAudio.size === 0) {
      actualizarUiMicrofono(false, "No se escuchó audio. Toca para intentar otra vez.");
      return;
    }

    ocultarError();
    actualizarEstadoPensando(true, "Apolo está escuchando tu mensaje y pensando...");

    const formData = new FormData();
    const extension = blobAudio.type.includes("mp4") ? "m4a" : (blobAudio.type.includes("ogg") ? "ogg" : "webm");
    formData.append("audio", blobAudio, `voz-apolo.${extension}`);
    if (estado.guiaActivaId) {
      formData.append("guia_id", estado.guiaActivaId);
    }

    try {
      const datos = await apiFetch("/api/voz", {
        method: "POST",
        body: formData
      });

      if (datos.transcripcion) {
        el["texto-transcripcion"].textContent = `Dijiste: "${datos.transcripcion}"`;
        el["texto-transcripcion"].hidden = false;
        estado.historial.push({ rol: "usuario", texto: datos.transcripcion });
      }

      if (datos.progreso) {
        actualizarLogros(datos.progreso);
      }

      if (datos.respuesta) {
        estado.historial.push({
          rol: "apolo",
          texto: datos.respuesta.mensaje_corto || ""
        });
        renderizarHistorial();
        renderizarRespuestaApolo(datos.respuesta, true);
      }
      el["estado-microfono"].textContent = "¡Listo! Toca el micrófono cuando quieras volver a hablar.";
    } catch (error) {
      mostrarError(error.message);
      el["estado-microfono"].textContent = "Hubo un problema con el audio. Puedes intentar de nuevo o usar los botones.";
    } finally {
      actualizarEstadoPensando(false);
    }
  }

  function iniciarReconocimientoRespaldo() {
    const Reconocimiento = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Reconocimiento) {
      mostrarError("Tu navegador no permite grabar voz aquí. Usa los botones grandes o el teclado opcional.");
      return;
    }

    const rec = new Reconocimiento();
    rec.lang = "es-MX";
    rec.interimResults = false;
    rec.maxAlternatives = 1;
    estado.reconocimientoVoz = rec;

    rec.onstart = () => {
      actualizarUiMicrofono(true, "Habla con calma... Toca otra vez cuando termines.");
    };
    rec.onresult = (evento) => {
      const frase = evento.results?.[0]?.[0]?.transcript || "";
      if (frase) {
        el["texto-transcripcion"].textContent = `Dijiste: "${frase}"`;
        el["texto-transcripcion"].hidden = false;
        enviarMensajeChat({ mensaje: frase });
      }
    };
    rec.onerror = () => {
      actualizarUiMicrofono(false, "No pude escucharte bien. Intenta otra vez o usa los botones grandes.");
    };
    rec.onend = () => {
      estado.reconocimientoVoz = null;
      actualizarUiMicrofono(false, "Usa tu voz para responder. No necesitas teclado.");
    };

    try {
      rec.start();
    } catch (_) {
      estado.reconocimientoVoz = null;
      actualizarUiMicrofono(false, "No se pudo iniciar el micrófono.");
    }
  }

  async function alternarMicrofono() {
    if (estado.ocupado && !estado.grabando) return;

    // Detener si ya está grabando
    if (estado.grabando) {
      if (estado.mediaRecorder && estado.mediaRecorder.state !== "inactive") {
        estado.mediaRecorder.stop();
        actualizarUiMicrofono(false, "Enviando tu voz a Apolo...");
      } else if (estado.reconocimientoVoz) {
        estado.reconocimientoVoz.stop();
        actualizarUiMicrofono(false, "Procesando tu voz...");
      }
      return;
    }

    // Pausar lectura de Apolo antes de escuchar al estudiante
    if ("speechSynthesis" in window) {
      try { window.speechSynthesis.cancel(); } catch (_) {}
    }

    // Prioridad 1: MediaRecorder -> POST /api/voz
    if (navigator.mediaDevices && typeof navigator.mediaDevices.getUserMedia === "function" && "MediaRecorder" in window) {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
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
          const blob = new Blob(estado.fragmentosAudio, { type: tipoFinal });
          detenerPistasAudio();
          estado.mediaRecorder = null;
          enviarAudioVoz(blob);
        });

        estado.mediaRecorder = recorder;
        recorder.start();
        actualizarUiMicrofono(true, "🎙️ Te escucho... Toca otra vez para enviar");
        anunciar("Micrófono encendido. Te escucho.");
        return;
      } catch (_) {
        detenerPistasAudio();
        // Si no hay permiso o falla MediaRecorder, intentamos respaldo Web Speech
      }
    }

    // Prioridad 2: SpeechRecognition en español
    iniciarReconocimientoRespaldo();
  }

  /* ==================== COMPARTIR GUÍAS Y COPIA ACCESIBLE ==================== */
  function abrirModalCompartir(guia) {
    const enlaceInfo = guia.enlace_compartir || {};
    const urlDirecta = enlaceInfo.url_directa || construirUrlGuia(guia.id);
    const textoInvitacion = enlaceInfo.texto_invitacion || `Prueba la misión "${guia.titulo}" en Apolo Educativo:`;
    const textoCompleto = `${textoInvitacion} ${urlDirecta}`;

    el["compartir-descripcion"].textContent = `Comparte "${guia.titulo}" para que entren directo a esta misión.`;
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

    let mensaje = ok ? "Enlace copiado" : "No se pudo copiar";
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

  /* ==================== MODO PROFE / FAMILIA Y GOOGLE OAUTH ==================== */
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

  async function iniciarSesionGoogleFirebase() {
    const cfg = estado.salud && estado.salud.firebase_publico;
    if (!cfg || !cfg.habilitado) {
      el["profe-estado-auth"].textContent = "Google OAuth no está configurado aún. Usa el acceso rápido.";
      return;
    }

    el["profe-estado-auth"].textContent = "Abriendo ventana segura de Google...";
    try {
      await cargarScriptExterno("https://www.gstatic.com/firebasejs/10.14.1/firebase-app-compat.js");
      await cargarScriptExterno("https://www.gstatic.com/firebasejs/10.14.1/firebase-auth-compat.js");

      if (!estado.firebaseAuthInicializado) {
        window.firebase.initializeApp({
          apiKey: cfg.apiKey,
          authDomain: cfg.authDomain,
          projectId: cfg.projectId
        });
        estado.firebaseAuthInicializado = true;
      }

      const proveedor = new window.firebase.auth.GoogleAuthProvider();
      const resultado = await window.firebase.auth().signInWithPopup(proveedor);
      const idToken = await resultado.user.getIdToken();
      await autenticarOAuth({ id_token: idToken });
      el["profe-paso-auth"].hidden = true;
      el["form-crear-guia"].hidden = false;
      el["profe-estado-auth"].textContent = "";
    } catch (error) {
      el["profe-estado-auth"].textContent = error.message || "No se pudo completar el acceso con Google.";
    }
  }

  function abrirModalProfe() {
    const autenticado = Boolean(estado.token && estado.usuario);
    el["profe-paso-auth"].hidden = autenticado;
    el["form-crear-guia"].hidden = !autenticado;
    el["profe-estado-crear"].textContent = "";
    if (estado.salud && estado.salud.firebase_publico && estado.salud.firebase_publico.habilitado) {
      el["btn-google-oauth"].hidden = false;
    }
    el["modal-profe"].showModal();
  }

  async function manejarCrearGuia(evento) {
    evento.preventDefault();
    const titulo = el["guia-titulo"].value.trim();
    const icono = el["guia-icono"].value.trim() || "🌟";
    const ambito = el["guia-ambito"].value;
    const descripcion_corta = el["guia-descripcion"].value.trim();
    const pasos = el["guia-pasos"].value
      .split(/\r?\n/)
      .map((linea) => linea.trim())
      .filter(Boolean);

    if (!titulo || !descripcion_corta || pasos.length < 2) {
      el["profe-estado-crear"].textContent = "Escribe un título, una descripción corta y al menos 2 pasos.";
      return;
    }

    el["btn-guardar-guia"].disabled = true;
    el["profe-estado-crear"].textContent = "Guardando tu guía educativa...";

    try {
      const datos = await apiFetch("/api/guias", {
        method: "POST",
        body: JSON.stringify({ titulo, icono, ambito, descripcion_corta, pasos })
      });
      await cargarGuias();
      el["form-crear-guia"].reset();
      el["guia-icono"].value = "🌟";
      el["modal-profe"].close();
      if (datos && datos.guia) {
        abrirModalCompartir(datos.guia);
      }
      anunciar("Guía creada y lista para compartir.");
    } catch (error) {
      el["profe-estado-crear"].textContent = error.message;
    } finally {
      el["btn-guardar-guia"].disabled = false;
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
    el["btn-tema"].addEventListener("click", alternarTema);
    el["btn-fuente"].addEventListener("click", alternarFuenteGrande);

    window.addEventListener("storage", (e) => {
      if (e.key === CLAVE_ESQUEMA) {
        const meta = document.querySelector('meta[name="color-scheme"]');
        if (meta) {
          meta.content = (e.newValue === "light" || e.newValue === "dark") ? e.newValue : "light dark";
        }
      }
    });

    // Selector de nombre sin teclado
    document.querySelectorAll(".btn-nombre").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".btn-nombre").forEach((otro) => otro.setAttribute("aria-pressed", "false"));
        btn.setAttribute("aria-pressed", "true");
        estado.nombreElegido = btn.getAttribute("data-nombre") || "Explorador";
      });
    });

    el["btn-entrar-nino"].addEventListener("click", () => {
      entrarComoInvitado(estado.nombreElegido);
    });

    el["btn-modo-profe"].addEventListener("click", abrirModalProfe);
    el["btn-abrir-profe-bienvenida"].addEventListener("click", abrirModalProfe);

    el["btn-ver-medallas"].addEventListener("click", () => {
      el["modal-medallas"].showModal();
    });

    el["btn-tab-mision"].addEventListener("click", () => mostrarVista("mision"));
    el["btn-tab-guias"].addEventListener("click", () => mostrarVista("guias"));

    el["btn-reiniciar-guia"].addEventListener("click", reiniciarGuiaActual);
    el["btn-cerrar-celebracion"].addEventListener("click", () => {
      el["banner-celebracion"].hidden = true;
    });
    el["btn-cerrar-error"].addEventListener("click", ocultarError);

    el["btn-escuchar-apolo"].addEventListener("click", () => {
      const texto = (estado.ultimaRespuesta && estado.ultimaRespuesta.texto_voz)
        || el["mensaje-apolo"].textContent;
      hablar(texto);
    });

    el["btn-auto-voz"].addEventListener("click", () => {
      const nuevo = !estado.autoVoz;
      aplicarEstadoAutoVoz(nuevo);
      guardarPref(CLAVE_AUTO_VOZ, nuevo ? "1" : "0");
      anunciar(nuevo ? "Lectura automática activada" : "Lectura automática desactivada");
    });

    el["btn-hablar"].addEventListener("click", alternarMicrofono);

    el["form-teclado"].addEventListener("submit", (e) => {
      e.preventDefault();
      const mensaje = el["input-mensaje"].value.trim();
      if (!mensaje || estado.ocupado) return;
      el["input-mensaje"].value = "";
      enviarMensajeChat({ mensaje });
    });

    // Copia con Invoker Commands + fallback único
    if ("CommandEvent" in window) {
      document.addEventListener("command", (evento) => {
        if (evento.command === "--copy") {
          copiarDesdeComando(evento.source, evento.target);
        }
      }, true);
    } else {
      document.addEventListener("click", (evento) => {
        if (evento.defaultPrevented) return;
        const boton = evento.target.closest('button[command="--copy"]');
        if (!boton) return;
        const objetivo = document.getElementById(boton.getAttribute("commandfor"));
        if (objetivo) {
          copiarDesdeComando(boton, objetivo);
        }
      });
    }

    // Modo Profe / Familia
    el["btn-google-oauth"].addEventListener("click", iniciarSesionGoogleFirebase);
    el["btn-profe-rapido"].addEventListener("click", async () => {
      el["btn-profe-rapido"].disabled = true;
      el["profe-estado-auth"].textContent = "Preparando sesión docente...";
      try {
        const datos = await apiFetch("/api/auth/invitado", {
          method: "POST",
          body: JSON.stringify({ nombre: "Profe" })
        });
        completarInicioSesion(datos);
        await cargarGuias();
        await cargarProgreso();
        el["profe-paso-auth"].hidden = true;
        el["form-crear-guia"].hidden = false;
        el["profe-estado-auth"].textContent = "";
      } catch (error) {
        el["profe-estado-auth"].textContent = error.message;
      } finally {
        el["btn-profe-rapido"].disabled = false;
      }
    });

    el["form-crear-guia"].addEventListener("submit", manejarCrearGuia);

    // Botón instalar PWA
    window.addEventListener("beforeinstallprompt", (evento) => {
      evento.preventDefault();
      estado.eventoInstalacionPwa = evento;
      el["btn-instalar-pwa"].hidden = false;
    });

    el["btn-instalar-pwa"].addEventListener("click", async () => {
      if (!estado.eventoInstalacionPwa) return;
      estado.eventoInstalacionPwa.prompt();
      try {
        await estado.eventoInstalacionPwa.userChoice;
      } catch (_) {}
      estado.eventoInstalacionPwa = null;
      el["btn-instalar-pwa"].hidden = true;
    });

    registrarFallbacksDialogo();
  }

  function registrarServiceWorker() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    }
  }

  /* ==================== ARRANQUE ==================== */
  async function iniciar() {
    mapearElementos();
    aplicarFuenteGrande(leerPref(CLAVE_FUENTE) === "1");
    aplicarEstadoAutoVoz(leerPref(CLAVE_AUTO_VOZ) !== "0");
    registrarEventos();
    registrarServiceWorker();
    renderizarBotonesSugeridos(BOTONES_RESPALDO);

    await cargarSalud();

    // Autenticación automática en 0 clics dentro de Telegram Mini App
    const tg = window.Telegram && window.Telegram.WebApp;
    if (tg && tg.initData) {
      try {
        tg.ready();
        if (typeof tg.expand === "function") tg.expand();
        el["estado-bienvenida"].textContent = "Conectando tu sesión de Telegram...";
        await autenticarOAuth({ telegram_init_data: tg.initData });
        const guiaInicial = estado.guiaCompartidaUrl && obtenerGuiaPorId(estado.guiaCompartidaUrl)
          ? estado.guiaCompartidaUrl
          : (estado.guiaActivaId || (estado.guias[0] && estado.guias[0].id) || "");
        if (guiaInicial) {
          await iniciarGuia(guiaInicial);
        }
        return;
      } catch (_) {
        el["estado-bienvenida"].textContent = "";
      }
    }

    // Reanudar sesión activa si existe JWT en sessionStorage
    const tokenGuardado = leerStorage(CLAVE_TOKEN);
    if (tokenGuardado) {
      estado.token = tokenGuardado;
      try {
        await cargarGuias();
        await cargarProgreso();
        if (estado.usuario) {
          el["vista-bienvenida"].hidden = true;
          el["vista-estudio"].hidden = false;
          if (estado.guiaCompartidaUrl && obtenerGuiaPorId(estado.guiaCompartidaUrl)) {
            await iniciarGuia(estado.guiaCompartidaUrl);
          } else if (estado.guiaActivaId && obtenerGuiaPorId(estado.guiaActivaId)) {
            await iniciarGuia(estado.guiaActivaId);
          } else {
            mostrarVista("guias");
          }
          return;
        }
      } catch (_) {
        estado.token = "";
        guardarStorage(CLAVE_TOKEN, null);
      }
    }

    // Cargar catálogo público de guías para mostrar vista previa si viene ?guia=...
    try {
      await cargarGuias();
    } catch (_) {}
  }

  document.addEventListener("DOMContentLoaded", iniciar);
})();
