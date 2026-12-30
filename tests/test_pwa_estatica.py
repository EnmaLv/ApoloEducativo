"""Pruebas estáticas de sincronización del Service Worker, caché y blindaje del shell PWA."""
from __future__ import annotations

import json
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
DIR_PUBLIC = RAIZ / "public"


def test_index_y_sw_sincronizan_version_del_shell():
    """`index.html` y `ARCHIVOS_SHELL` en `sw.js` deben compartir exactamente `?v=` para CSS y JS."""
    html = (DIR_PUBLIC / "index.html").read_text(encoding="utf-8")
    sw = (DIR_PUBLIC / "sw.js").read_text(encoding="utf-8")

    match_css = re.search(r'href="(/estilos\.css\?v=[^"]+)"', html)
    match_js = re.search(r'src="(/app\.js\?v=[^"]+)"', html)
    assert match_css is not None, "index.html debe versionar /estilos.css?v=..."
    assert match_js is not None, "index.html debe versionar /app.js?v=..."

    url_css = match_css.group(1)
    url_js = match_js.group(1)
    version_css = url_css.split("?v=", 1)[1]
    version_js = url_js.split("?v=", 1)[1]
    assert version_css == version_js, "CSS y JS deben compartir la misma versión en index.html"

    match_cache = re.search(r'CACHE_SHELL\s*=\s*"apolo-educativo-shell-v(\d+)"', sw)
    assert match_cache is not None, "sw.js debe declarar CACHE_SHELL = 'apolo-educativo-shell-vN'"
    assert int(match_cache.group(1)) >= 11
    assert 'CACHE_SHELL = "apolo-educativo-shell-v11"' in sw
    assert version_css == "20261230v11"
    assert f'"{url_css}"' in sw, f"ARCHIVOS_SHELL en sw.js debe incluir {url_css}"
    assert f'"{url_js}"' in sw, f"ARCHIVOS_SHELL en sw.js debe incluir {url_js}"
    assert 'id="profe-paso-pendiente"' in html
    assert 'id="profe-panel-admin"' in html


def test_sw_usa_network_first_sin_cache_first_viejo():
    """`sw.js` no debe conservar el fallback cache-first (`return enCache || enRed`)."""
    sw = (DIR_PUBLIC / "sw.js").read_text(encoding="utf-8")
    assert "return enCache || enRed" not in sw
    assert "ignoreSearch: true" in sw
    assert 'url.pathname.startsWith("/api/")' in sw


def test_vercel_json_exige_revalidacion_del_shell():
    """`vercel.json` debe incluir `must-revalidate` para `/index.html`, `/estilos.css` y `/app.js`."""
    datos = json.loads((RAIZ / "vercel.json").read_text(encoding="utf-8"))
    headers_por_ruta = {
        entrada["source"]: {h["key"].lower(): h["value"] for h in entrada.get("headers", [])}
        for entrada in datos.get("headers", [])
    }

    for ruta in ("/index.html", "/estilos.css", "/app.js"):
        assert ruta in headers_por_ruta, f"Falta cabecera Cache-Control para {ruta} en vercel.json"
        cache_control = headers_por_ruta[ruta].get("cache-control", "")
        assert "must-revalidate" in cache_control, f"{ruta} debe incluir must-revalidate"

    assert "/sw.js" in headers_por_ruta
    assert "no-store" in headers_por_ruta["/sw.js"].get("cache-control", "")


def test_formularios_y_registro_sw_blindados():
    """Formularios clave evitan GET nativo y `app.js` actualiza SW sin caché HTTP y envía `X-Firebase-Id-Token`."""
    html = (DIR_PUBLIC / "index.html").read_text(encoding="utf-8")
    app_js = (DIR_PUBLIC / "app.js").read_text(encoding="utf-8")

    assert re.search(r'id="form-chat"[^>]*action="javascript:void\(0\)"', html)
    assert re.search(r'id="form-respuesta-guia"[^>]*action="javascript:void\(0\)"', html)
    assert 'updateViaCache: "none"' in app_js
    assert '"X-Firebase-Id-Token"' in app_js
