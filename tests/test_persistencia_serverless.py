"""Pruebas de regresión de persistencia cloud serverless (Firestore REST sin service account).

Verifica que en entornos Vercel sin `FIREBASE_SERVICE_ACCOUNT_JSON`:
1. `MemoriaEducativa` mantiene `usar_firestore == False` (cero llamadas HTTP en `/api/chat`),
   pero activa `usar_firestore_publico == True` cuando existen `FIREBASE_PROJECT_ID` y
   `FIREBASE_WEB_API_KEY`.
2. Instancia A publica una guía docente con `X-Firebase-Id-Token` verificado y persiste
   en `apolo_educativo_guias/{id}` con `Authorization: Bearer <id_token>` y `creada_por == uid_firebase`;
   Instancia B (SQLite vacío nuevo) recupera la guía en `GET /api/guias` y `GET /api/guias/{id}`
   usando `?key=<web_api_key>`.
3. Instancia A emite un código corto de mochila `AP-XXXX` (autenticando vía `accounts:signUp`
   y guardando en `apolo_educativo_mochilas/{codigo}`); Instancia B (SQLite vacío nuevo)
   restaura el progreso enviando únicamente `{"codigo_o_pase": codigo}`.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

import api.index as api_index
from asistente import config, seguridad
from asistente.memoria import ClienteFirestoreREST, MemoriaEducativa
from asistente.seguridad import IdentidadUsuario, LimitadorTasa, emitir_jwt_sesion
from asistente.tutor import TutorPedagogico

PROJECT_ID = "apolo-educativo"
WEB_API_KEY = "AIzaFake"
UID_DOCENTE_FB = "fb_uid_profe_99"
TOKEN_DOCENTE_FB = "fb-id-token-docente-rs256-mock"
TOKEN_ADMIN_FB = "fb-id-token-admin-rs256-mock"
TOKEN_ANONIMO_FB = "fb-id-token-anonimo-mock"


class _LLMPruebaServerless:
    """Doble mínimo de LLM para evitar llamadas externas en pruebas de persistencia."""

    def completar_json(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {
            "mensaje_corto": "Excelente, vamos paso a paso con calma.",
            "reto_visual": "1) Mira la palabra  2) Cuenta despacio",
            "botones_sugeridos": [
                {"id": "confirmar_paso", "texto": "Ya hice este paso", "icono": "✅"},
                {"id": "pedir_pista", "texto": "Dame otra pista", "icono": "💡"},
            ],
        }


def _crear_nube_mock() -> tuple[httpx.MockTransport, dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Simula Cloud Firestore REST v1 y Firebase Auth `accounts:signUp` en RAM."""
    nube: dict[str, dict[str, Any]] = {}
    llamadas: list[dict[str, Any]] = []
    prefijo_docs = f"/v1/projects/{PROJECT_ID}/databases/(default)/documents/"

    def _handler(request: httpx.Request) -> httpx.Response:
        parsed = urlparse(str(request.url))
        qs = parse_qs(parsed.query)
        headers = {k.lower(): v for k, v in request.headers.items()}
        cuerpo_json: dict[str, Any] | None = None
        if request.content:
            try:
                cuerpo_json = json.loads(request.content.decode("utf-8"))
            except ValueError:
                cuerpo_json = None

        llamadas.append(
            {
                "method": request.method,
                "host": parsed.netloc,
                "path": parsed.path,
                "query": {k: v[0] for k, v in qs.items()},
                "auth": headers.get("authorization", ""),
                "body": cuerpo_json,
            }
        )

        # 1. Firebase Auth anónimo para escritura de mochilas
        if parsed.netloc == "identitytoolkit.googleapis.com" and parsed.path == "/v1/accounts:signUp":
            if qs.get("key", [""])[0] != WEB_API_KEY:
                return httpx.Response(400, json={"error": {"message": "API_KEY_INVALID"}})
            return httpx.Response(
                200,
                json={"idToken": TOKEN_ANONIMO_FB, "expiresIn": "3600", "localId": "anon_mock_1"},
            )

        # 2. Cloud Firestore REST v1
        if parsed.netloc == "firestore.googleapis.com" and parsed.path.startswith(prefijo_docs):
            rel = parsed.path[len(prefijo_docs):].strip("/")
            partes = rel.split("/")

            # Escritura de documento: PATCH /{coleccion}/{doc_id}
            if request.method == "PATCH" and len(partes) == 2:
                coleccion, doc_id = partes
                auth = headers.get("authorization", "")
                if coleccion == "apolo_educativo_guias" and auth != f"Bearer {TOKEN_DOCENTE_FB}":
                    return httpx.Response(403, json={"error": {"message": "Missing docente Bearer"}})
                if coleccion == "apolo_educativo_mochilas" and auth != f"Bearer {TOKEN_ANONIMO_FB}":
                    return httpx.Response(403, json={"error": {"message": "Missing anon Bearer"}})
                if coleccion == "apolo_educativo_docentes" and auth not in (
                    f"Bearer {TOKEN_DOCENTE_FB}",
                    f"Bearer {TOKEN_ADMIN_FB}",
                ):
                    return httpx.Response(403, json={"error": {"message": "Missing docente/admin Bearer"}})
                fields = (cuerpo_json or {}).get("fields", {})
                doc_fs = {
                    "name": f"projects/{PROJECT_ID}/databases/(default)/documents/{coleccion}/{doc_id}",
                    "fields": fields,
                }
                nube[f"{coleccion}/{doc_id}"] = doc_fs
                return httpx.Response(200, json=doc_fs)

            # Lectura individual: GET /{coleccion}/{doc_id}
            if request.method == "GET" and len(partes) == 2:
                coleccion, doc_id = partes
                auth = headers.get("authorization", "")
                if coleccion == "apolo_educativo_docentes" and auth not in (
                    f"Bearer {TOKEN_DOCENTE_FB}",
                    f"Bearer {TOKEN_ADMIN_FB}",
                ):
                    return httpx.Response(403, json={"error": {"message": "Missing docente/admin Bearer"}})
                if qs.get("key", [""])[0] != WEB_API_KEY:
                    return httpx.Response(403, json={"error": {"message": "Missing API key"}})
                clave = f"{coleccion}/{doc_id}"
                doc_fs = nube.get(clave)
                if doc_fs is None:
                    return httpx.Response(404, json={"error": {"code": 404, "message": "Not found"}})
                return httpx.Response(200, json=doc_fs)

            # Listado de colección: GET /{coleccion}
            if request.method == "GET" and len(partes) == 1:
                coleccion = partes[0]
                auth = headers.get("authorization", "")
                if coleccion == "apolo_educativo_docentes" and auth != f"Bearer {TOKEN_ADMIN_FB}":
                    return httpx.Response(403, json={"error": {"message": "Missing admin Bearer"}})
                col_prefix = f"{coleccion}/"
                if qs.get("key", [""])[0] != WEB_API_KEY:
                    return httpx.Response(403, json={"error": {"message": "Missing API key"}})
                docs = [v for k, v in nube.items() if k.startswith(col_prefix)]
                return httpx.Response(200, json={"documents": docs})

        return httpx.Response(404, json={"error": {"message": f"Ruta no simulada: {request.url}"}})

    return httpx.MockTransport(_handler), nube, llamadas


def _crear_instancia_memoria(ruta_sqlite: Path, transport: httpx.MockTransport) -> MemoriaEducativa:
    """Crea una `MemoriaEducativa` real (sin service account) con `httpx.MockTransport`."""
    mem = MemoriaEducativa(ruta_sqlite=ruta_sqlite)
    mem.firestore._http.close()
    mem.firestore._http = httpx.Client(transport=transport, timeout=4.0)
    return mem


@pytest.fixture
def entorno_serverless(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Configura un entorno tipo Vercel sin cuenta de servicio y con Firestore REST simulado."""
    monkeypatch.setattr(config, "FIREBASE_PROJECT_ID", PROJECT_ID)
    monkeypatch.setattr(config, "FIREBASE_WEB_API_KEY", WEB_API_KEY)
    monkeypatch.setattr(config, "FIREBASE_SERVICE_ACCOUNT_JSON", "")
    monkeypatch.setattr(config, "FIRESTORE_COLLECTION_PREFIX", "apolo_educativo")
    monkeypatch.setattr(config, "JWT_SECRET", "secreto-jwt-serverless-regression-2026")

    transport, nube, llamadas = _crear_nube_mock()

    mem_previa = api_index.app.state.memoria
    llm_previo = api_index.app.state.llm
    tutor_previo = api_index.app.state.tutor
    limitador_previo = seguridad.limitador_tasa

    llm_falso = _LLMPruebaServerless()
    limitador_aislado = LimitadorTasa(limite_por_minuto=40)
    tutor_aislado = TutorPedagogico(llm=llm_falso, limitador=limitador_aislado)  # type: ignore[arg-type]

    api_index.app.state.llm = llm_falso
    api_index.app.state.tutor = tutor_aislado
    seguridad.limitador_tasa = limitador_aislado

    def _verificar_fb_falso(token: str) -> IdentidadUsuario:
        if token == TOKEN_DOCENTE_FB:
            return IdentidadUsuario(
                uid=UID_DOCENTE_FB,
                rol="docente",
                metodo_auth="firebase_oauth2",
                nombre="Profe Marta",
                email="marta@escuela.edu",
            )
        if token == TOKEN_ADMIN_FB:
            return IdentidadUsuario(
                uid="fb_uid_admin_creador",
                rol="docente",
                metodo_auth="firebase_oauth2",
                nombre="Enmanuel Admin",
                email="medina.enma1234@gmail.com",
                es_admin=True,
            )
        raise seguridad.ErrorAutenticacion("Token Firebase inválido", codigo_http=401)

    monkeypatch.setattr(api_index, "verificar_token_firebase", _verificar_fb_falso)

    instancias: list[MemoriaEducativa] = []

    def _nueva_instancia(nombre_dir: str) -> tuple[TestClient, MemoriaEducativa]:
        mem = _crear_instancia_memoria(tmp_path / nombre_dir / "memoria.db", transport)
        instancias.append(mem)
        api_index.app.state.memoria = mem
        seguridad.limitador_tasa.configurar_almacen(mem)
        return TestClient(api_index.app), mem

    try:
        yield {
            "nueva_instancia": _nueva_instancia,
            "nube": nube,
            "llamadas": llamadas,
        }
    finally:
        for mem in instancias:
            mem.firestore.cerrar()
        api_index.app.state.memoria = mem_previa
        api_index.app.state.llm = llm_previo
        api_index.app.state.tutor = tutor_previo
        seguridad.limitador_tasa = limitador_previo


def test_guias_docentes_persisten_en_firestore_entre_instancias_serverless(
    entorno_serverless: dict[str, Any],
):
    """Sin service account: `/api/chat` no llama Firestore, pero `POST /api/guias` persiste y B recupera."""
    nueva_instancia = entorno_serverless["nueva_instancia"]
    nube: dict[str, dict[str, Any]] = entorno_serverless["nube"]
    llamadas: list[dict[str, Any]] = entorno_serverless["llamadas"]

    # Instancia A
    client_a, mem_a = nueva_instancia("instancia_a")
    assert mem_a.usar_firestore is False
    assert mem_a.usar_firestore_publico is True
    assert mem_a.firestore.tiene_cuenta_servicio is False

    # 1. `/api/chat` NO debe disparar ninguna llamada HTTP a Firestore
    r_inv = client_a.post("/api/auth/invitado", json={"nombre": "Mateo"})
    assert r_inv.status_code == 200
    headers_nino = {"Authorization": f"Bearer {r_inv.json()['token']}"}

    r_chat = client_a.post(
        "/api/chat",
        headers=headers_nino,
        json={"mensaje": "Hola Apolo", "modo": "chat"},
    )
    assert r_chat.status_code == 200
    assert llamadas == []

    # 2. Antes de aprobar a Marta (`UID_DOCENTE_FB`), `POST /api/guias` con X-Firebase-Id-Token devuelve 403
    jwt_docente = emitir_jwt_sesion(
        uid=UID_DOCENTE_FB,
        rol="docente",
        nombre="Profe Marta",
        metodo_origen="firebase_oauth2",
        email="marta@escuela.edu",
    )
    payload_guia = {
        "titulo": "Contando sílabas con ritmo",
        "ambito": "lenguaje",
        "descripcion_corta": "Separa sílabas cortas en tres pasos tranquilos.",
        "pasos": [
            "Lee la palabra casa y da una palmada por sílaba.",
            "Haz lo mismo con la palabra mesa.",
            "Elige una palabra de tres sílabas y cuéntalas.",
        ],
    }
    r_forb = client_a.post(
        "/api/guias",
        headers={
            "Authorization": f"Bearer {jwt_docente}",
            "X-Firebase-Id-Token": TOKEN_DOCENTE_FB,
        },
        json=payload_guia,
    )
    assert r_forb.status_code == 403

    # Verificar regla 5/5 en apolo_educativo_docentes: prohibido acceso sin Bearer o con TOKEN_ANONIMO_FB
    url_doc_docente = (
        f"https://firestore.googleapis.com/v1/projects/{PROJECT_ID}"
        f"/databases/(default)/documents/apolo_educativo_docentes/{UID_DOCENTE_FB}?key={WEB_API_KEY}"
    )
    assert mem_a.firestore._http.get(url_doc_docente).status_code == 403
    assert mem_a.firestore._http.get(
        url_doc_docente,
        headers={"Authorization": f"Bearer {TOKEN_ANONIMO_FB}"},
    ).status_code == 403
    assert mem_a.firestore._http.patch(url_doc_docente, json={"fields": {}}).status_code == 403
    assert mem_a.firestore._http.patch(
        url_doc_docente,
        headers={"Authorization": f"Bearer {TOKEN_ANONIMO_FB}"},
        json={"fields": {}},
    ).status_code == 403

    # Aprobar a Marta en Instancia A (escribe certificado_servidor firmado en apolo_educativo_docentes con TOKEN_ADMIN_FB)
    mem_a.guardar_solicitud_docente(
        uid=UID_DOCENTE_FB,
        email="marta@escuela.edu",
        nombre="Profe Marta",
        estado="aprobado",
        decidido_por="medina.enma1234@gmail.com",
        id_token=TOKEN_ADMIN_FB,
    )
    clave_docente = f"apolo_educativo_docentes/{UID_DOCENTE_FB}"
    assert clave_docente in nube
    doc_docente = ClienteFirestoreREST.documento_a_dict(nube[clave_docente])
    assert doc_docente["estado"] == "aprobado"
    assert doc_docente.get("certificado_servidor")

    reg_marta = mem_a.obtener_solicitud_docente(UID_DOCENTE_FB, id_token=TOKEN_DOCENTE_FB)
    assert reg_marta is not None and reg_marta["estado"] == "aprobado"

    # Ahora sí, Marta publica guía con `X-Firebase-Id-Token` en Instancia A
    r_crear = client_a.post(
        "/api/guias",
        headers={
            "Authorization": f"Bearer {jwt_docente}",
            "X-Firebase-Id-Token": TOKEN_DOCENTE_FB,
        },
        json=payload_guia,
    )
    assert r_crear.status_code == 201
    guia_creada = r_crear.json()["guia"]
    guia_id = guia_creada["id"]
    assert guia_creada["creada_por"] == UID_DOCENTE_FB

    # Verificar PATCH hacia apolo_educativo_guias/{id} con Bearer firebase_id_token
    clave_doc = f"apolo_educativo_guias/{guia_id}"
    assert clave_doc in nube
    doc_guardado = ClienteFirestoreREST.documento_a_dict(nube[clave_doc])
    assert doc_guardado["id"] == guia_id
    assert doc_guardado["creada_por"] == UID_DOCENTE_FB

    patches_guia = [
        c for c in llamadas
        if c["method"] == "PATCH" and c["path"].endswith(f"/{clave_doc}")
    ]
    assert len(patches_guia) == 1
    assert patches_guia[0]["auth"] == f"Bearer {TOKEN_DOCENTE_FB}"

    # 3. Instancia B (nuevo contenedor Vercel con SQLite completamente vacío)
    llamadas.clear()
    client_b, mem_b = nueva_instancia("instancia_b")
    assert mem_b.usar_firestore is False
    assert mem_b.usar_firestore_publico is True
    assert mem_b._local.leer_guia(guia_id) is None

    # `GET /api/guias` recupera la guía usando `?key=AIzaFake`
    r_lista = client_b.get("/api/guias")
    assert r_lista.status_code == 200
    ids_listados = [g["id"] for g in r_lista.json()["guias"]]
    assert guia_id in ids_listados

    gets_lista = [
        c for c in llamadas
        if c["method"] == "GET" and c["path"].endswith("/apolo_educativo_guias")
    ]
    assert len(gets_lista) >= 1
    assert gets_lista[0]["query"].get("key") == WEB_API_KEY

    # Instancia C con SQLite vacío prueba `GET /api/guias/{id}` directo
    llamadas.clear()
    client_c, mem_c = nueva_instancia("instancia_c")
    assert mem_c._local.leer_guia(guia_id) is None

    r_detalle = client_c.get(f"/api/guias/{guia_id}")
    assert r_detalle.status_code == 200
    assert r_detalle.json()["guia"]["id"] == guia_id
    assert r_detalle.json()["guia"]["creada_por"] == UID_DOCENTE_FB

    gets_detalle = [
        c for c in llamadas
        if c["method"] == "GET" and c["path"].endswith(f"/{clave_doc}")
    ]
    assert len(gets_detalle) == 1
    assert gets_detalle[0]["query"].get("key") == WEB_API_KEY


def test_codigo_mochila_persiste_en_firestore_entre_instancias_serverless(
    entorno_serverless: dict[str, Any],
):
    """Instancia A guarda código `AP-XXXX` vía `accounts:signUp`; Instancia B restaura solo con el código."""
    nueva_instancia = entorno_serverless["nueva_instancia"]
    nube: dict[str, dict[str, Any]] = entorno_serverless["nube"]
    llamadas: list[dict[str, Any]] = entorno_serverless["llamadas"]

    # Instancia A: estudiante avanza y genera código corto de mochila
    client_a, mem_a = nueva_instancia("mochila_instancia_a")
    r_inv = client_a.post("/api/auth/invitado", json={"nombre": "Lucía"})
    assert r_inv.status_code == 200
    uid_est = r_inv.json()["usuario"]["uid"]
    headers_est = {"Authorization": f"Bearer {r_inv.json()['token']}"}
    mem_a.sumar_estrella(uid_est, cantidad=3)

    r_mochila = client_a.post("/api/progreso/mochila", headers=headers_est)
    assert r_mochila.status_code == 200
    codigo = r_mochila.json()["codigo"]
    assert re.fullmatch(r"AP-[23456789ABCDEFGHJKLMNPQRSTUVWXYZ]{4}", codigo)

    # Confirmar login anónimo en Identity Toolkit y escritura en apolo_educativo_mochilas/{codigo}
    signups = [
        c for c in llamadas
        if c["host"] == "identitytoolkit.googleapis.com" and c["path"] == "/v1/accounts:signUp"
    ]
    assert len(signups) == 1
    assert signups[0]["query"].get("key") == WEB_API_KEY

    clave_doc = f"apolo_educativo_mochilas/{codigo}"
    assert clave_doc in nube
    patches_mochila = [
        c for c in llamadas
        if c["method"] == "PATCH" and c["path"].endswith(f"/{clave_doc}")
    ]
    assert len(patches_mochila) == 1
    assert patches_mochila[0]["auth"] == f"Bearer {TOKEN_ANONIMO_FB}"

    # Instancia B (SQLite completamente vacío): restaurar enviando SOLO `{"codigo_o_pase": codigo}`
    llamadas.clear()
    client_b, mem_b = nueva_instancia("mochila_instancia_b")
    assert mem_b.obtener_estado_usuario(f"mochila_{codigo}").get("tema_actual") == ""

    r_restaurar = client_b.post("/api/progreso/restaurar", json={"codigo_o_pase": codigo})
    assert r_restaurar.status_code == 200
    datos_rest = r_restaurar.json()
    assert datos_rest["usuario"]["uid"] == uid_est
    assert datos_rest["usuario"]["nombre"] == "Lucía"
    assert datos_rest["progreso"]["estrellas"] == 3

    gets_mochila = [
        c for c in llamadas
        if c["method"] == "GET" and c["path"].endswith(f"/{clave_doc}")
    ]
    assert len(gets_mochila) == 1
    assert gets_mochila[0]["query"].get("key") == WEB_API_KEY
