// Service worker de las pantallas de celular de campo (`/celular/` y `/asistencia/`).
// Se genera al compilar (src/app/sw-campo.js/route.ts) con la versión del despliegue adentro:
// cada versión nueva cambia el archivo, el navegador la instala sola y borra lo guardado por la
// anterior. Así no quedan pantallas viejas pegadas.
//
// - Páginas: primero la red (siempre la versión nueva si hay señal); sin señal, la última guardada.
// - Pedazos de la app (/_next/static, con huella en el nombre): se guardan y se sirven del celular.
// - La API no pasa por acá: lo cargado sin señal lo maneja la cola de la pantalla.
// - Sólo controla esas dos pantallas: el resto de Gestión no se entera de que existe.

export const PAGINAS_CAMPO = ["/celular/", "/asistencia/"] as const;

export function codigoServiceWorker(version: string): string {
  const v = JSON.stringify(version.replace(/[^A-Za-z0-9._-]/g, "").slice(0, 64) || "local");
  return `// Suite Juviar · pantallas de campo sin señal (versión ${JSON.parse(v)})
"use strict";
var VERSION = ${v};
var CACHE = "campo-" + VERSION;
var PAGINAS = ${JSON.stringify(PAGINAS_CAMPO)};
var EXTRAS = ["/isotipo-enav-juviar.png"];
// Con señal débil, una página que no contesta en este tiempo se muestra de lo guardado.
var ESPERA_PAGINA_MS = 6000;

function mismoOrigen(url) { return url.origin === self.location.origin; }
function esApi(url) { return url.pathname.indexOf("/api/") === 0 || url.pathname.indexOf("/backend/") === 0; }
function claveDe(url) { return url.pathname.endsWith("/") || /\\.[a-z0-9]+$/i.test(url.pathname) ? url.pathname : url.pathname + "/"; }

function guardar(cache, url) {
  return fetch(url, { cache: "no-store", credentials: "same-origin" }).then(function (r) {
    if (r.ok && r.type === "basic") return cache.put(url, r);
  }).catch(function () {});
}

function piezasDe(html) {
  var urls = [], re = /(?:src|href)="(\\/_next\\/static\\/[^"]+)"/g, m;
  while ((m = re.exec(html))) urls.push(m[1].replace(/&amp;/g, "&"));
  return urls;
}

self.addEventListener("install", function (event) {
  event.waitUntil(caches.open(CACHE).then(function (cache) {
    return Promise.all(PAGINAS.map(function (pagina) {
      return fetch(pagina, { cache: "no-store", credentials: "same-origin" }).then(function (r) {
        if (!r.ok) return;
        return r.clone().text().then(function (html) {
          return cache.put(pagina, r).then(function () {
            return Promise.all(piezasDe(html).map(function (u) { return guardar(cache, u); }));
          });
        });
      }).catch(function () {});
    }).concat(EXTRAS.map(function (u) { return guardar(cache, u); })));
  }).then(function () { return self.skipWaiting(); }));
});

self.addEventListener("activate", function (event) {
  event.waitUntil(caches.keys().then(function (nombres) {
    return Promise.all(nombres.filter(function (n) { return n.indexOf("campo-") === 0 && n !== CACHE; })
      .map(function (n) { return caches.delete(n); }));
  }).then(function () { return self.clients.claim(); }));
});

self.addEventListener("message", function (event) {
  var datos = event.data || {};
  if (datos.tipo !== "guardar" || !Array.isArray(datos.urls)) return;
  event.waitUntil(caches.open(CACHE).then(function (cache) {
    return Promise.all(datos.urls.slice(0, 300).map(function (u) {
      var url;
      try { url = new URL(u, self.location.origin); } catch (e) { return null; }
      if (!mismoOrigen(url) || esApi(url)) return null;
      var clave = url.pathname.indexOf("/_next/") === 0 ? url.pathname + url.search : claveDe(url);
      return cache.match(clave).then(function (ya) { return ya || guardar(cache, clave); });
    }));
  }));
});

function pagina(event, url) {
  var clave = claveDe(url);
  var red = fetch(event.request).then(function (r) {
    if (r.ok && r.type === "basic") {
      var copia = r.clone();
      caches.open(CACHE).then(function (cache) { cache.put(clave, copia); });
    }
    return r;
  });
  var guardada = caches.open(CACHE).then(function (cache) { return cache.match(clave); });
  var espera = new Promise(function (ok) { setTimeout(ok, ESPERA_PAGINA_MS); }).then(function () { return guardada; });
  return Promise.race([red.catch(function () { return guardada; }), espera]).then(function (r) {
    if (r) return r;
    return red.catch(function () { return guardada; }).then(function (x) {
      return x || new Response("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>" +
        "<p style='font:18px system-ui;padding:24px'>No hay señal y esta pantalla todavía no se abrió en este celular. " +
        "Abrila una vez con señal para poder usarla después sin señal.</p>",
        { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } });
    });
  });
}

self.addEventListener("fetch", function (event) {
  var req = event.request;
  if (req.method !== "GET") return;
  var url = new URL(req.url);
  if (!mismoOrigen(url) || esApi(url)) return;
  if (req.mode === "navigate") { event.respondWith(pagina(event, url)); return; }
  if (url.pathname.indexOf("/_next/static/") === 0) {
    event.respondWith(caches.open(CACHE).then(function (cache) {
      return cache.match(req).then(function (ya) {
        return ya || fetch(req).then(function (r) { if (r.ok) cache.put(req, r.clone()); return r; });
      });
    }));
    return;
  }
  // Imágenes y datos de navegación de Next: la red primero; sin señal, lo guardado.
  event.respondWith(fetch(req).then(function (r) {
    if (r.ok && r.type === "basic") { var copia = r.clone(); caches.open(CACHE).then(function (c) { c.put(req, copia); }); }
    return r;
  }).catch(function () {
    return caches.open(CACHE).then(function (c) { return c.match(req, { ignoreSearch: url.pathname.indexOf("/_next/") !== 0 }); })
      .then(function (r) { return r || Response.error(); });
  }));
});
`;
}
