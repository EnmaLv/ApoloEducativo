"""Pruebas E2E del sistema de aprobación docente, notificaciones firmadas y anti-adulteración."""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

import api.index as api_index
from asistente import config, notificaciones, seguridad
from asistente.memoria import MemoriaEducativa
from asistente.seguridad import IdentidadUsuario, LimitadorTasa, emitir_jwt_sesion
from asistente.tutor import TutorPedagogico

ADMIN_EMAIL = "medina.enma1234@gmail.com"


class _LLMDobleDocentes:
    """Doble mínimo de LLM para aislar pruebas de aprobación docente."""

    def completar_json(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {
            "mensaje_corto": "Vamos paso a paso.",
            "reto_visual": "1) Mira  2) Responde",
            "botones_sugeridos": [],
        }


@pytest.fixture
def entorno_docentes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Aísla MemoriaEducativa, cooldown de solicitudes, correo Resend y configuración JWT."""
    monkeypatch.setattr(config, "JWT_SECRET", "secreto-jwt-aprobacion-docentes-2026")
    monkeypatch.setattr(config, "ADMIN_DOCENTE_EMAIL", ADMIN_EMAIL)
    monkeypatch.setenv("ADMIN_DOCENTE_EMAIL", ADMIN_EMAIL)
    monkeypatch.setenv("RESEND_API_KEY", "re_test_fake_key_123")
    monkeypatch.setenv("RESEND_FROM_EMAIL", "Apolo Educativo <onboarding@resend.dev>")
    monkeypatch.setenv("PUBLIC_APP_URL", "https://apolo-educativo.vercel.app")

    mem_previa = api_index.app.state.memoria
    llm_previo = api_index.app.state.llm
    tutor_previo = api_index.app.state.tutor
    limitador_previo = seguridad.limitador_tasa
    cooldowns_previos = getattr(api_index.app.state, "cooldown_solicitud_docente", None)

    ruta_db = tmp_path / "docentes_e2e.db"
    mem = MemoriaEducativa(ruta_sqlite=ruta_db, usar_firestore=False)
    llm = _LLMDobleDocentes()
    limitador = LimitadorTasa(limite_por_minuto=40)
    tutor = TutorPedagogico(llm=llm, limitador=limitador)  # type: ignore[arg-type]

    api_index.app.state.memoria = mem
    api_index.app.state.llm = llm
    api_index.app.state.tutor = tutor
    api_index.app.state.cooldown_solicitud_docente = {}
    seguridad.limitador_tasa = limitador

    correos_enviados: list[dict[str, Any]] = []

    def _mock_resend(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == notificaciones.URL_RESEND_EMAILS
        assert request.headers.get("authorization") == "Bearer re_test_fake_key_123"
        carga = json.loads(request.content.decode("utf-8"))
        correos_enviados.append(carga)
        return httpx.Response(200, json={"id": f"email_mock_{len(correos_enviados)}"})

    transport_resend = httpx.MockTransport(_mock_resend)
    orig_post_json = notificaciones._post_json

    def _post_json_mock(url: str, *, payload: dict[str, Any], headers: dict[str, str] | None = None, http_client: httpx.Client | None = None) -> httpx.Response:
        if http_client is not None:
            return orig_post_json(url, payload=payload, headers=headers, http_client=http_client)
        with httpx.Client(transport=transport_resend, timeout=5.0) as cliente:
            return cliente.post(url, json=payload, headers=headers)

    monkeypatch.setattr(notificaciones, "_post_json", _post_json_mock)

    cliente = TestClient(api_index.app)
    try:
        yield {
            "client": cliente,
            "memoria": mem,
            "ruta_db": ruta_db,
            "correos": correos_enviados,
            "transport_resend": transport_resend,
        }
    finally:
        api_index.app.state.memoria = mem_previa
        api_index.app.state.llm = llm_previo
        api_index.app.state.tutor = tutor_previo
        api_index.app.state.cooldown_solicitud_docente = cooldowns_previos
        seguridad.limitador_tasa = limitador_previo


def _extraer_tokens_decision(cuerpo_texto: str) -> tuple[str, str]:
    """Extrae los tokens firmados de aceptar y rechazar desde el texto del correo."""
    urls = re.findall(r"https?://[^\s\"'<>]+/api/docentes/decidir\?token=[^\s\"'<>]+", cuerpo_texto)
    assert len(urls) >= 2, f"Se esperaban al menos 2 enlaces de decisión en el correo, hallados: {urls}"
    tokens: dict[str, str] = {}
    for url in urls:
        parsed = urlparse(url)
        tok = unquote(parse_qs(parsed.query)["token"][0])
        claims = seguridad.verificar_token_decision_docente(tok)
        tokens[str(claims["decision"])] = tok
    assert "aprobado" in tokens and "rechazado" in tokens
    return tokens["aprobado"], tokens["rechazado"]


def test_envio_resend_y_flujo_completo_get_no_muta_y_post_decide(
    entorno_docentes: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
):
    """Resend envía enlaces firmados al creador; GET no muta estado y POST aprueba/rechaza."""
    client: TestClient = entorno_docentes["client"]
    memoria: MemoriaEducativa = entorno_docentes["memoria"]
    correos: list[dict[str, Any]] = entorno_docentes["correos"]

    def _verificar_fb(token: str) -> IdentidadUsuario:
        if token == "tok_profe_nuevo":
            return IdentidadUsuario(
                uid="uid_profe_enma",
                rol="docente",
                metodo_auth="firebase_oauth2",
                nombre="Profe Carla",
                email="carla@colegio.edu",
            )
        if token == "tok_profe_rechazar":
            return IdentidadUsuario(
                uid="uid_profe_pedro",
                rol="docente",
                metodo_auth="firebase_oauth2",
                nombre="Pedro",
                email="pedro@colegio.edu",
            )
        raise seguridad.ErrorAutenticacion("Token inválido", 401)

    monkeypatch.setattr(api_index, "verificar_token_firebase", _verificar_fb)

    # 1. Carla inicia sesión Google solicitando rol docente -> queda pendiente y se envía correo por Resend
    r_oauth = client.post(
        "/api/auth/oauth",
        json={"id_token": "tok_profe_nuevo", "rol_solicitado": "docente"},
    )
    assert r_oauth.status_code == 200
    datos_oauth = r_oauth.json()
    assert datos_oauth["usuario"]["rol"] == "nino"
    assert datos_oauth["usuario"]["estado_docente"] == "pendiente"
    assert datos_oauth["notificacion_enviada"] is True

    assert len(correos) == 1
    correo = correos[0]
    assert correo["to"] == [ADMIN_EMAIL]
    assert "carla@colegio.edu" in correo["text"]
    assert "carla@colegio.edu" in correo["html"]
    tok_aprobar, tok_rechazar = _extraer_tokens_decision(correo["text"])

    # También confirmar que `enviar_solicitud_aprobacion_docente` acepta `http_client` directo con MockTransport
    with httpx.Client(transport=entorno_docentes["transport_resend"]) as http_cli:
        res_directo = notificaciones.enviar_solicitud_aprobacion_docente(
            uid="uid_directo",
            email="directo@escuela.edu",
            nombre="Profe Directo",
            nota="Matemática 5.º",
            http_client=http_cli,
        )
    assert res_directo["enviado"] is True
    assert res_directo["canal"] == "resend"
    assert res_directo["destinatario"] == ADMIN_EMAIL
    assert "/api/docentes/decidir?token=" in res_directo["url_aprobar"]
    assert "/api/docentes/decidir?token=" in res_directo["url_rechazar"]

    # 2. GET /api/docentes/decidir NO muta el estado (protección contra escáneres de correo)
    r_get = client.get(f"/api/docentes/decidir?token={tok_aprobar}")
    assert r_get.status_code == 200
    assert "text/html" in r_get.headers.get("content-type", "")
    assert "<form" in r_get.text.lower()
    assert memoria.docente_esta_aprobado("uid_profe_enma", "carla@colegio.edu") is False
    reg_antes = memoria.obtener_solicitud_docente("uid_profe_enma")
    assert reg_antes is not None and reg_antes["estado"] == "pendiente"

    # 3. POST /api/docentes/decidir sí aprueba
    r_post_ok = client.post("/api/docentes/decidir", data={"token": tok_aprobar})
    assert r_post_ok.status_code == 200
    assert "text/html" in r_post_ok.headers.get("content-type", "")
    assert memoria.docente_esta_aprobado("uid_profe_enma", "carla@colegio.edu") is True

    # 4. POST /api/docentes/estado actualiza el JWT de Carla a rol="docente"
    r_estado = client.post(
        "/api/docentes/estado",
        headers={"Authorization": f"Bearer {datos_oauth['token']}"},
    )
    assert r_estado.status_code == 200
    d_estado = r_estado.json()
    assert d_estado["usuario"]["rol"] == "docente"
    assert d_estado["usuario"]["estado_docente"] == "aprobado"
    assert d_estado["es_admin"] is False

    # 5. Caso de rechazo mediante enlace firmado
    r_pedro = client.post(
        "/api/auth/oauth",
        json={"id_token": "tok_profe_rechazar", "rol_solicitado": "docente"},
    )
    assert r_pedro.status_code == 200
    _, tok_rechazar_pedro = _extraer_tokens_decision(correos[-1]["text"])
    r_get_rej = client.get(f"/api/docentes/decidir?token={tok_rechazar_pedro}")
    assert r_get_rej.status_code == 200
    assert memoria.obtener_solicitud_docente("uid_profe_pedro")["estado"] == "pendiente"  # type: ignore[index]

    r_post_rej = client.post("/api/docentes/decidir", data={"token": tok_rechazar_pedro})
    assert r_post_rej.status_code == 200
    assert memoria.docente_esta_aprobado("uid_profe_pedro", "pedro@colegio.edu") is False
    assert memoria.obtener_solicitud_docente("uid_profe_pedro")["estado"] == "rechazado"  # type: ignore[index]

    # Token adulterado -> 401 en GET y POST
    assert client.get(f"/api/docentes/decidir?token={tok_rechazar}adulterado").status_code == 401
    assert client.post("/api/docentes/decidir", data={"token": tok_aprobar + "x"}).status_code == 401


def test_solicitar_aplica_cooldown_429_y_no_filtra_enlaces_decision(
    entorno_docentes: dict[str, Any],
):
    """`POST /api/docentes/solicitar` devuelve 429 en reintentos inmediatos y nunca filtra URLs firmadas."""
    client: TestClient = entorno_docentes["client"]
    correos: list[dict[str, Any]] = entorno_docentes["correos"]

    jwt_solicitante = emitir_jwt_sesion(
        uid="uid_spam_docente",
        rol="nino",
        nombre="Sofía",
        metodo_origen="firebase_oauth2",
        email="sofia@escuela.edu",
        estado_docente="no_solicitado",
    )
    headers = {"Authorization": f"Bearer {jwt_solicitante}"}

    r1 = client.post(
        "/api/docentes/solicitar",
        headers=headers,
        json={"nota": "Profe de 4.º grado en Escuela Norte"},
    )
    assert r1.status_code == 200
    cuerpo = r1.json()
    assert cuerpo["estado_docente"] == "pendiente"
    assert cuerpo["usuario"]["rol"] == "nino"
    assert cuerpo["notificacion"]["enviado"] is True
    assert len(correos) == 1
    assert "Escuela Norte" in correos[0]["text"]

    # Ningún enlace firmado de decisión debe filtrarse al solicitante
    texto_resp = json.dumps(cuerpo)
    assert "/api/docentes/decidir" not in texto_resp
    assert "url_aprobar" not in texto_resp
    assert "url_rechazar" not in texto_resp

    # Reintento inmediato -> HTTP 429 con Retry-After
    r2 = client.post(
        "/api/docentes/solicitar",
        headers=headers,
        json={"nota": "Reintento inmediato"},
    )
    assert r2.status_code == 429
    assert int(r2.headers.get("Retry-After", "0")) >= 1
    assert len(correos) == 1


def test_anti_adulteracion_sqlite_y_certificado_servidor(entorno_docentes: dict[str, Any]):
    """Alterar manualmente `estado='aprobado'` sin `certificado_servidor` HS256 válido se rechaza."""
    memoria: MemoriaEducativa = entorno_docentes["memoria"]
    ruta_db: Path = entorno_docentes["ruta_db"]

    uid = "uid_atacante_1"
    memoria.guardar_solicitud_docente(
        uid=uid,
        email="atacante@escuela.edu",
        nombre="Atacante",
        estado="pendiente",
    )
    assert memoria.docente_esta_aprobado(uid, "atacante@escuela.edu") is False

    # 1. Manipulación directa en SQLite cambiando solo estado="aprobado" (conservando certificado de "pendiente")
    with sqlite3.connect(str(ruta_db)) as con:
        fila = con.execute("SELECT datos_json FROM docentes WHERE uid = ?", (uid,)).fetchone()
        assert fila is not None
        datos = json.loads(fila[0])
        datos["estado"] = "aprobado"
        con.execute("UPDATE docentes SET datos_json = ? WHERE uid = ?", (json.dumps(datos), uid))
        con.commit()

    assert memoria.obtener_solicitud_docente(uid) is None
    assert memoria.docente_esta_aprobado(uid, "atacante@escuela.edu") is False

    # 2. Registro forjado sin `certificado_servidor`
    doc_sin_cert = {"uid": "uid_sin_cert", "email": "fake@escuela.edu", "estado": "aprobado"}
    assert MemoriaEducativa._validar_registro_docente(doc_sin_cert, uid_esperado="uid_sin_cert") is None

    # 3. Certificado válido emitido para otro UID
    cert_ajeno = seguridad.emitir_certificado_docente(
        uid="otro_uid",
        email="otro@escuela.edu",
        nombre="Otro",
        estado="aprobado",
        decidido_por=ADMIN_EMAIL,
    )
    doc_ajeno = {
        "uid": "uid_suplantador",
        "email": "sup@escuela.edu",
        "estado": "aprobado",
        "certificado_servidor": cert_ajeno,
    }
    assert MemoriaEducativa._validar_registro_docente(doc_ajeno, uid_esperado="uid_suplantador") is None


def test_endpoints_panel_admin_bloquean_no_admin_y_permiten_creador(
    entorno_docentes: dict[str, Any],
):
    """`GET /api/docentes/solicitudes` y `POST /api/docentes/admin/decidir`: 403 a no-admins, 200 al creador."""
    client: TestClient = entorno_docentes["client"]
    memoria: MemoriaEducativa = entorno_docentes["memoria"]

    memoria.guardar_solicitud_docente(
        uid="uid_sol_1",
        email="elena@escuela.edu",
        nombre="Elena",
        estado="pendiente",
        nota="3.º grado",
    )

    jwt_nino = emitir_jwt_sesion(uid="nino_1", rol="nino", nombre="Leo")
    jwt_docente_normal = emitir_jwt_sesion(
        uid="doc_normal",
        rol="docente",
        nombre="Profe Normal",
        metodo_origen="firebase_oauth2",
        email="normal@escuela.edu",
        estado_docente="aprobado",
        es_admin=False,
    )
    jwt_admin = emitir_jwt_sesion(
        uid="admin_creador",
        rol="docente",
        nombre="Enmanuel",
        metodo_origen="firebase_oauth2",
        email=ADMIN_EMAIL,
        estado_docente="aprobado",
        es_admin=True,
    )

    # No-admins reciben 403 en listar y decidir
    for jwt_no_admin in (jwt_nino, jwt_docente_normal):
        headers = {"Authorization": f"Bearer {jwt_no_admin}"}
        assert client.get("/api/docentes/solicitudes", headers=headers).status_code == 403
        assert client.post(
            "/api/docentes/admin/decidir",
            headers=headers,
            json={"uid": "uid_sol_1", "email": "elena@escuela.edu", "nombre": "Elena", "decision": "aprobado"},
        ).status_code == 403

    # Creador recibe 200 al listar y al aprobar en 1 clic
    headers_admin = {"Authorization": f"Bearer {jwt_admin}"}
    r_list = client.get("/api/docentes/solicitudes", headers=headers_admin)
    assert r_list.status_code == 200
    solicitudes = r_list.json()["solicitudes"]
    assert any(s["uid"] == "uid_sol_1" and s["estado"] == "pendiente" for s in solicitudes)

    r_dec = client.post(
        "/api/docentes/admin/decidir",
        headers=headers_admin,
        json={"uid": "uid_sol_1", "email": "elena@escuela.edu", "nombre": "Elena", "decision": "aprobado"},
    )
    assert r_dec.status_code == 200
    assert r_dec.json()["ok"] is True
    assert r_dec.json()["solicitud"]["estado"] == "aprobado"
    assert memoria.docente_esta_aprobado("uid_sol_1", "elena@escuela.edu") is True
