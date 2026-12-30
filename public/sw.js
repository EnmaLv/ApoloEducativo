/* Service Worker de Apolo Educativo
   Cachea únicamente el cascarón estático de la PWA.
   NUNCA cachea respuestas de /api/* ni peticiones de otros orígenes. */

const CACHE_SHELL = "apolo-educativo-shell-v11";
const ARCHIVOS_SHELL = [
  "/",
  "/index.html",
  "/estilos.css?v=20261230v11",
  "/app.js?v=20261230v11",
  "/manifest.webmanifest",
  "/iconos/apolo.svg",
  "/iconos/apolo-192.png",
  "/iconos/apolo-512.png"
];

self.addEventListener("install", (evento) => {
  evento.waitUntil(
    caches.open(CACHE_SHELL).then((cache) => cache.addAll(ARCHIVOS_SHELL))
  );
  self.skipWaiting();
});

self.addEventListener("activate", (evento) => {
  evento.waitUntil(
    caches.keys().then((nombres) =>
      Promise.all(
        nombres
          .filter((nombre) => nombre !== CACHE_SHELL)
          .map((nombre) => caches.delete(nombre))
      )
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (evento) => {
  const solicitud = evento.request;

  // Solo manejamos GET del mismo origen
  if (solicitud.method !== "GET") {
    return;
  }

  const url = new URL(solicitud.url);
  if (url.origin !== self.location.origin) {
    return;
  }

  // Regla crítica: JAMÁS cachear /api/*
  if (url.pathname.startsWith("/api/")) {
    evento.respondWith(fetch(solicitud));
    return;
  }

  // Para navegación HTML: red primero con actualización de caché y respaldo offline
  if (solicitud.mode === "navigate") {
    evento.respondWith(
      fetch(solicitud)
        .then((respuesta) => {
          if (respuesta && respuesta.ok && respuesta.type === "basic") {
            const copia = respuesta.clone();
            caches.open(CACHE_SHELL).then((cache) => cache.put("/index.html", copia));
          }
          return respuesta;
        })
        .catch(() =>
          caches.match(solicitud).then((exacto) =>
            exacto || caches.match("/index.html")
          )
        )
    );
    return;
  }

  // Para TODOS los demás recursos del shell (CSS, JS, manifest, iconos):
  // red primero con actualización de caché y respaldo offline
  evento.respondWith(
    fetch(solicitud)
      .then((respuesta) => {
        if (respuesta && respuesta.ok && respuesta.type === "basic") {
          const copia = respuesta.clone();
          caches.open(CACHE_SHELL).then((cache) => cache.put(solicitud, copia));
        }
        return respuesta;
      })
      .catch(() =>
        caches.match(solicitud).then((exacto) =>
          exacto || caches.match(url.pathname, { ignoreSearch: true })
        )
      )
  );
});
