"""Pruebas de integración del webhook de Telegram sobre `api.index:app`.

Usa `fastapi.testclient.TestClient` y `httpx.MockTransport` para capturar
todas las llamadas salientes a `api.telegram.org` sin acceso a red real.
Verifica:
- Rechazo HTTP 403 cuando `TELEGRAM_WEBHOOK_SECRET` no coincide.
- Comando `/start` y deep-link `/start guia_lenguaje-visual-1`.
- Mensaje de texto, nota de voz (`voice` -> `getFile` -> descarga -> STT -> tutor)
  y botón inline (`callback_query` -> `answerCallbackQuery`).
- `sendChatAction(action="typing")` siempre ANTES de `sendMessage`.
- `reply_markup.inline_keyboard` con todos los `callback_data <= 64` bytes y
  botón `web_app` apuntando a la PWA HTTPS.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import api.index as api_index
from asistente import config, seguridad
from asistente.memoria import MemoriaEducativa
from asistente.seguridad import LimitadorTasa
from asistente.tutor import TutorPedagogico

SECRETO_WEBHOOK = "secreto-webhook-telegram-prueba-2026"
TOKEN_BOT_PRUEBA = "123456789:TokenPruebaWebhookTelegramApoloXYZ"
URL_PWA_HTTPS = "https://apolo-educativo.vercel.app"


class _LLMVozSimulado:
    """LLM determinista con soporte de JSON pedagógico y transcripción de voz."""

    def __init__(self, transcripcion: str = "Ya hice este paso"):
        self.transcripcion = transcripcion
        self.audios_recibidos: list[tuple[bytes, str]] = []

    def completar_json(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {
            "mensaje_corto": "Paso claro y breve. Observa la primera pista y cuéntame qué ves.",
            "reto_visual": "🔎 Paso actual ➜ 💡 Tu idea",
            "botones_sugeridos": [
                {"id": "confirmar_paso", "texto": "Ya hice este paso", "icono": "✅"},
                {"id": "pedir_pista", "texto": "Dame otra pista", "icono": "💡"},
                {"id": "ejemplo_visual", "texto": "Ver ejemplo visual", "icono": "🎨"},
                {"id": "ver_estrellas", "texto": "Mis estrellas", "icono": "🌟"},
            ],
        }

    def transcribir_audio(self, audio_bytes: bytes, mime_type: str = "audio/ogg") -> str:
        self.audios_recibidos.append((audio_bytes, mime_type))
        return self.transcripcion


@pytest.fixture
def entorno_telegram(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Prepara app FastAPI aislada con transporte mock hacia `api.telegram.org`."""
    llamadas: list[dict[str, Any]] = []
    audio_falso = b"OggS-audio-infantil-de-prueba"

    def _handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        registro: dict[str, Any] = {
            "method": request.method,
            "url": url,
            "api_method": url.rsplit("/", 1)[-1],
            "body": None,
        }
        if request.method == "POST" and request.content:
            registro["body"] = json.loads(request.content.decode("utf-8"))
        llamadas.append(registro)

        if "/getFile" in url:
            return httpx.Response(200, json={"ok": True, "result": {"file_path": "voice/nota_1.ogg"}})
        if "/file/bot" in url:
            return httpx.Response(200, content=audio_falso, headers={"content-type": "audio/ogg"})
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 42}})

    transport = httpx.MockTransport(_handler)

    monkeypatch.setattr(config, "TELEGRAM_WEBHOOK_SECRET", SECRETO_WEBHOOK)
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", TOKEN_BOT_PRUEBA)
    monkeypatch.setattr(config, "PUBLIC_APP_URL", URL_PWA_HTTPS)

    mem_previa = api_index.app.state.memoria
    llm_previo = api_index.app.state.llm
    tutor_previo = api_index.app.state.tutor
    transport_previo = api_index.app.state.telegram_transport
    limitador_previo = seguridad.limitador_tasa

    mem_aislada = MemoriaEducativa(ruta_sqlite=tmp_path / "tg_test.db", usar_firestore=False)
    llm_falso = _LLMVozSimulado()
    limitador_aislado = LimitadorTasa(limite_por_minuto=60)
    tutor_aislado = TutorPedagogico(llm=llm_falso, limitador=limitador_aislado)  # type: ignore[arg-type]

    api_index.app.state.memoria = mem_aislada
    api_index.app.state.llm = llm_falso
    api_index.app.state.tutor = tutor_aislado
    api_index.app.state.telegram_transport = transport
    seguridad.limitador_tasa = limitador_aislado

    cliente = TestClient(api_index.app)
    try:
        yield {
            "client": cliente,
            "llamadas": llamadas,
            "llm": llm_falso,
            "memoria": mem_aislada,
            "audio_falso": audio_falso,
        }
    finally:
        api_index.app.state.memoria = mem_previa
        api_index.app.state.llm = llm_previo
        api_index.app.state.tutor = tutor_previo
        api_index.app.state.telegram_transport = transport_previo
        seguridad.limitador_tasa = limitador_previo


def _validar_teclado_y_typing(llamadas: list[dict[str, Any]], url_esperada_prefijo: str = URL_PWA_HTTPS):
    """Valida typing previo a sendMessage, callback_data <= 64 bytes y botón web_app HTTPS."""
    metodos = [c["api_method"] for c in llamadas]
    assert "sendChatAction" in metodos
    assert "sendMessage" in metodos

    idx_typing = metodos.index("sendChatAction")
    idx_send = metodos.index("sendMessage")
    assert idx_typing < idx_send
    assert llamadas[idx_typing]["body"]["action"] == "typing"

    cuerpo_send = llamadas[idx_send]["body"]
    reply_markup = cuerpo_send.get("reply_markup")
    assert isinstance(reply_markup, dict)
    filas = reply_markup.get("inline_keyboard")
    assert isinstance(filas, list) and len(filas) >= 1

    encontro_web_app = False
    for fila in filas:
        for boton in fila:
            if "callback_data" in boton:
                bytes_cb = boton["callback_data"].encode("utf-8")
                assert 1 <= len(bytes_cb) <= 64, f"callback_data inválido: {boton['callback_data']}"
            if "web_app" in boton:
                url_app = boton["web_app"]["url"]
                assert url_app.startswith("https://")
                assert url_app.startswith(url_esperada_prefijo)
                encontro_web_app = True

    assert encontro_web_app is True, "Falta el botón web_app apuntando a la PWA HTTPS."
    return cuerpo_send


def test_webhook_rechaza_secreto_invalido_403(entorno_telegram: dict[str, Any]):
    """Sin cabecera o con secreto incorrecto, el webhook responde HTTP 403."""
    client: TestClient = entorno_telegram["client"]
    resp_sin = client.post("/api/telegram/webhook", json={"update_id": 1})
    assert resp_sin.status_code == 403

    resp_mal = client.post(
        "/api/telegram/webhook",
        headers={"X-Telegram-Bot-Api-Secret-Token": "secreto-erroneo"},
        json={"update_id": 2},
    )
    assert resp_mal.status_code == 403
    assert entorno_telegram["llamadas"] == []


def test_webhook_comando_start_muestra_guias_y_mini_app(entorno_telegram: dict[str, Any]):
    """`/start` envía typing, mensaje de bienvenida y botones de guías + web_app."""
    client: TestClient = entorno_telegram["client"]
    resp = client.post(
        "/api/telegram/webhook",
        headers={"X-Telegram-Bot-Api-Secret-Token": SECRETO_WEBHOOK},
        json={
            "update_id": 10,
            "message": {
                "message_id": 1,
                "chat": {"id": 5001},
                "from": {"id": 5001, "first_name": "Lucía"},
                "text": "/start",
            },
        },
    )
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    cuerpo = _validar_teclado_y_typing(entorno_telegram["llamadas"])
    assert "Lucía" in cuerpo["text"]


def test_webhook_deep_link_start_guia_compartida(entorno_telegram: dict[str, Any]):
    """`/start guia_lenguaje-visual-1` inicia la guía compartida y enlaza `?guia=...`."""
    client: TestClient = entorno_telegram["client"]
    resp = client.post(
        "/api/telegram/webhook",
        headers={"X-Telegram-Bot-Api-Secret-Token": SECRETO_WEBHOOK},
        json={
            "update_id": 11,
            "message": {
                "message_id": 2,
                "chat": {"id": 5002},
                "from": {"id": 5002, "first_name": "Nicolás"},
                "text": "/start guia_lenguaje-visual-1",
            },
        },
    )
    assert resp.status_code == 200
    cuerpo = _validar_teclado_y_typing(entorno_telegram["llamadas"])
    assert "Detective de Palabras" in cuerpo["text"]

    # Verificar que el botón web_app apunta específicamente a la guía compartida
    botones_web = [
        b["web_app"]["url"]
        for fila in cuerpo["reply_markup"]["inline_keyboard"]
        for b in fila
        if "web_app" in b
    ]
    assert any("?guia=lenguaje-visual-1" in u for u in botones_web)


def test_webhook_mensaje_de_texto(entorno_telegram: dict[str, Any]):
    """Un mensaje de texto dispara typing previo y sendMessage con botones grandes."""
    client: TestClient = entorno_telegram["client"]
    resp = client.post(
        "/api/telegram/webhook",
        headers={"X-Telegram-Bot-Api-Secret-Token": SECRETO_WEBHOOK},
        json={
            "update_id": 12,
            "message": {
                "message_id": 3,
                "chat": {"id": 5003},
                "from": {"id": 5003, "first_name": "Camila"},
                "text": "Ayúdame paso a paso con mi tarea de lenguaje",
            },
        },
    )
    assert resp.status_code == 200
    _validar_teclado_y_typing(entorno_telegram["llamadas"])


def test_webhook_nota_de_voz_getfile_descarga_transcribe_y_responde(entorno_telegram: dict[str, Any]):
    """Nota de voz ejecuta typing -> getFile -> descarga -> transcripción -> sendMessage."""
    client: TestClient = entorno_telegram["client"]
    entorno_telegram["llm"].transcripcion = "no entendí este paso"
    resp = client.post(
        "/api/telegram/webhook",
        headers={"X-Telegram-Bot-Api-Secret-Token": SECRETO_WEBHOOK},
        json={
            "update_id": 13,
            "message": {
                "message_id": 4,
                "chat": {"id": 5004},
                "from": {"id": 5004, "first_name": "Tomás"},
                "voice": {"file_id": "voice_file_abc", "mime_type": "audio/ogg"},
            },
        },
    )
    assert resp.status_code == 200

    llamadas = entorno_telegram["llamadas"]
    metodos = [c["api_method"] for c in llamadas]
    assert "getFile" in metodos
    assert any("/file/bot" in c["url"] for c in llamadas)
    assert len(entorno_telegram["llm"].audios_recibidos) == 1
    assert entorno_telegram["llm"].audios_recibidos[0][0] == entorno_telegram["audio_falso"]

    cuerpo = _validar_teclado_y_typing(llamadas)
    assert "no entendí este paso" in cuerpo["text"]


def test_webhook_callback_query_responde_callback_y_envia_botones(entorno_telegram: dict[str, Any]):
    """Toque de botón inline ejecuta answerCallbackQuery, typing y sendMessage."""
    client: TestClient = entorno_telegram["client"]
    # Primero iniciar una guía para el usuario
    mem: MemoriaEducativa = entorno_telegram["memoria"]
    mem.guardar_estado_usuario(
        "tg_5005",
        {
            "nombre": "Emma",
            "rol": "telegram",
            "guia_activa": "lenguaje-visual-1",
            "paso_actual": 1,
            "total_pasos": 4,
            "esperando_confirmacion": True,
            "estrellas": 0,
        },
    )

    resp = client.post(
        "/api/telegram/webhook",
        headers={"X-Telegram-Bot-Api-Secret-Token": SECRETO_WEBHOOK},
        json={
            "update_id": 14,
            "callback_query": {
                "id": "cb_query_99",
                "from": {"id": 5005, "first_name": "Emma"},
                "data": "accion:confirmar_paso",
                "message": {"chat": {"id": 5005}, "message_id": 77},
            },
        },
    )
    assert resp.status_code == 200
    llamadas = entorno_telegram["llamadas"]
    metodos = [c["api_method"] for c in llamadas]
    assert "answerCallbackQuery" in metodos
    idx_cb = metodos.index("answerCallbackQuery")
    assert llamadas[idx_cb]["body"]["callback_query_id"] == "cb_query_99"

    cuerpo = _validar_teclado_y_typing(llamadas)
    assert "estrella" in cuerpo["text"].lower()
    estado_final = mem.obtener_estado_usuario("tg_5005")
    assert estado_final["estrellas"] == 1
    assert estado_final["paso_actual"] == 2
