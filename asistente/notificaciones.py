"""Notificaciones de aprobación docente para el creador de Apolo Educativo.

Envía correos electrónicos con enlaces firmados HS256 (Aceptar / Rechazar) al
administrador creador usando canales ligeros sin dependencias externas nuevas:
1. Resend API (`RESEND_API_KEY`)
2. SMTP SSL / STARTTLS (`SMTP_USER` + `SMTP_PASS`)
3. Webhook HTTP de correo (`APOLO_MAIL_WEBHOOK_URL`)
Adicionalmente, si `TELEGRAM_BOT_TOKEN` y `TELEGRAM_ADMIN_CHAT_ID` están
configurados, envía un aviso breve con botones interactivos al chat del creador.
"""
from __future__ import annotations

from email.message import EmailMessage
import hashlib
import hmac
import html
import os
import smtplib
import time
from typing import Any
from urllib.parse import quote

import httpx

from . import config, seguridad
from .registro import registrar

URL_RESEND_EMAILS = "https://api.resend.com/emails"
TIMEOUT_NOTIFICACION_SEG = 10.0


def _leer_opcion(nombre: str, defecto: str = "") -> str:
    """Lee configuración en caliente desde `os.environ` con respaldo en `config`."""
    if nombre in os.environ:
        valor_env = (os.environ.get(nombre) or "").strip()
        return valor_env if valor_env else defecto
    valor_cfg = getattr(config, nombre, None)
    if valor_cfg is not None:
        texto = str(valor_cfg).strip()
        if texto:
            return texto
    return defecto


def _leer_puerto_smtp() -> int:
    bruto = _leer_opcion("SMTP_PORT", "465")
    try:
        puerto = int(bruto)
        return puerto if 1 <= puerto <= 65535 else 465
    except (TypeError, ValueError):
        return 465


def _limpiar_linea_header(valor: str, max_len: int = 200) -> str:
    """Elimina CR/LF y caracteres de control para prevenir CRLF Email Header Injection."""
    texto = str(valor or "").replace("\r", " ").replace("\n", " ")
    texto = "".join(ch for ch in texto if (ch >= " " and ch != "\x7f") or ch == "\t")
    return " ".join(texto.split()).strip()[:max_len]


def _construir_correo_aprobacion(
    *,
    uid: str,
    email: str,
    nombre: str,
    nota: str,
    url_aprobar: str,
    url_rechazar: str,
) -> tuple[str, str, str]:
    """Construye asunto, cuerpo HTML editorial y respaldo de texto plano."""
    nombre_limpio = _limpiar_linea_header(nombre, 80) or "Docente"
    email_limpio = _limpiar_linea_header(email, 160) or "Sin correo registrado"
    uid_limpio = _limpiar_linea_header(uid, 120)
    nota_limpia = _limpiar_linea_header(nota, 300)

    asunto = _limpiar_linea_header(
        f"[Apolo Educativo] Solicitud de acceso docente: {nombre_limpio}",
        200,
    )

    nombre_esc = html.escape(nombre_limpio)
    email_esc = html.escape(email_limpio)
    uid_esc = html.escape(uid_limpio)
    nota_esc = html.escape(nota_limpia)
    url_aprobar_esc = html.escape(url_aprobar, quote=True)
    url_rechazar_esc = html.escape(url_rechazar, quote=True)

    bloque_nota_html = ""
    if nota_esc:
        bloque_nota_html = (
            '<tr><td style="padding:10px 0;border-top:1px solid #ECEAE3;color:#57534E;font-size:14px;">'
            f'<strong style="color:#1C1917;">Nota del solicitante:</strong><br>{nota_esc}'
            "</td></tr>"
        )

    cuerpo_html = f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{html.escape(asunto)}</title>
</head>
<body style="margin:0;padding:24px 12px;background-color:#F7F6F2;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#1C1917;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:600px;margin:0 auto;">
    <tr>
      <td style="background-color:#FFFFFF;border:1px solid #E7E5DF;border-radius:16px;padding:32px 28px;box-shadow:0 4px 18px rgba(28,25,23,0.05);">
        <p style="margin:0 0 8px 0;font-size:12px;font-weight:700;letter-spacing:0.08em;text-transform:uppercase;color:#15803D;">
          Apolo Educativo &middot; Verificación Docente
        </p>
        <h1 style="margin:0 0 14px 0;font-size:22px;line-height:1.3;color:#1C1917;">
          Nueva solicitud de acceso como docente
        </h1>
        <p style="margin:0 0 20px 0;font-size:15px;line-height:1.6;color:#44403C;">
          Una persona ha solicitado permiso para crear y publicar guías educativas en Apolo Educativo.
          Revisa sus datos y elige si deseas aprobar o rechazar la solicitud.
        </p>

        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#FAF9F5;border:1px solid #ECEAE3;border-radius:12px;padding:16px 18px;margin-bottom:24px;">
          <tr>
            <td style="padding:6px 0;font-size:14px;color:#57534E;">
              <strong style="color:#1C1917;">Nombre:</strong> {nombre_esc}
            </td>
          </tr>
          <tr>
            <td style="padding:6px 0;border-top:1px solid #ECEAE3;font-size:14px;color:#57534E;">
              <strong style="color:#1C1917;">Correo:</strong> {email_esc}
            </td>
          </tr>
          <tr>
            <td style="padding:6px 0;border-top:1px solid #ECEAE3;font-size:13px;color:#78716C;">
              <strong style="color:#1C1917;">ID de cuenta:</strong> <code>{uid_esc}</code>
            </td>
          </tr>
          {bloque_nota_html}
        </table>

        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-bottom:24px;">
          <tr>
            <td align="center" style="padding:6px 0;">
              <a href="{url_aprobar_esc}" style="display:inline-block;background-color:#15803D;color:#FFFFFF;text-decoration:none;font-weight:700;font-size:15px;padding:13px 24px;border-radius:10px;margin:4px 6px;">
                ✅ Aceptar como Docente
              </a>
              <a href="{url_rechazar_esc}" style="display:inline-block;background-color:#DC2626;color:#FFFFFF;text-decoration:none;font-weight:700;font-size:15px;padding:13px 24px;border-radius:10px;margin:4px 6px;">
                ❌ Rechazar solicitud
              </a>
            </td>
          </tr>
        </table>

        <div style="border-top:1px solid #ECEAE3;padding-top:16px;font-size:12px;line-height:1.6;color:#78716C;">
          <p style="margin:0 0 8px 0;">
            Por seguridad, al abrir cualquiera de los botones verás una pantalla rápida de confirmación antes de aplicar el cambio. Estos enlaces caducan en 7 días.
          </p>
          <p style="margin:0 0 6px 0;word-break:break-all;">
            <strong>Enlace para aceptar:</strong><br>
            <a href="{url_aprobar_esc}" style="color:#15803D;">{url_aprobar_esc}</a>
          </p>
          <p style="margin:0;word-break:break-all;">
            <strong>Enlace para rechazar:</strong><br>
            <a href="{url_rechazar_esc}" style="color:#DC2626;">{url_rechazar_esc}</a>
          </p>
        </div>
      </td>
    </tr>
  </table>
</body>
</html>"""

    lineas_texto = [
        "Apolo Educativo - Nueva solicitud de acceso docente",
        "",
        f"Nombre: {nombre_limpio}",
        f"Correo: {email_limpio}",
        f"ID de cuenta: {uid_limpio}",
    ]
    if nota_limpia:
        lineas_texto.append(f"Nota del solicitante: {nota_limpia}")
    lineas_texto.extend(
        [
            "",
            "Aceptar como Docente:",
            url_aprobar,
            "",
            "Rechazar solicitud:",
            url_rechazar,
            "",
            "Nota: por seguridad, el enlace abrirá una página de confirmación y caduca en 7 días.",
        ]
    )
    cuerpo_texto = "\n".join(lineas_texto)
    return asunto, cuerpo_html, cuerpo_texto


def _post_json(
    url: str,
    *,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
    http_client: httpx.Client | None = None,
) -> httpx.Response:
    if http_client is not None:
        return http_client.post(url, json=payload, headers=headers)
    with httpx.Client(timeout=TIMEOUT_NOTIFICACION_SEG, follow_redirects=True) as cliente:
        return cliente.post(url, json=payload, headers=headers)


def _enviar_via_resend(
    *,
    api_key: str,
    from_email: str,
    destinatario: str,
    reply_to: str,
    asunto: str,
    cuerpo_html: str,
    cuerpo_texto: str,
    http_client: httpx.Client | None = None,
) -> bool:
    from_limpio = _limpiar_linea_header(from_email, 200)
    destinatario_limpio = _limpiar_linea_header(destinatario, 160)
    asunto_limpio = _limpiar_linea_header(asunto, 200)
    reply_to_limpio = _limpiar_linea_header(reply_to, 160)
    carga: dict[str, Any] = {
        "from": from_limpio,
        "to": [destinatario_limpio],
        "subject": asunto_limpio,
        "html": cuerpo_html,
        "text": cuerpo_texto,
    }
    if reply_to_limpio and "@" in reply_to_limpio:
        carga["reply_to"] = reply_to_limpio

    resp = _post_json(
        URL_RESEND_EMAILS,
        payload=carga,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        http_client=http_client,
    )
    if 200 <= resp.status_code < 300:
        return True
    registrar("docente_notificacion_error", canal="resend", codigo_http=resp.status_code)
    return False


def _enviar_via_smtp(
    *,
    host: str,
    port: int,
    user: str,
    password: str,
    destinatario: str,
    reply_to: str,
    asunto: str,
    cuerpo_html: str,
    cuerpo_texto: str,
) -> bool:
    asunto_limpio = _limpiar_linea_header(asunto, 200)
    user_limpio = _limpiar_linea_header(user, 160)
    destinatario_limpio = _limpiar_linea_header(destinatario, 160)
    reply_to_limpio = _limpiar_linea_header(reply_to, 160)
    mensaje = EmailMessage()
    mensaje["Subject"] = asunto_limpio
    mensaje["From"] = f"Apolo Educativo <{user_limpio}>"
    mensaje["To"] = destinatario_limpio
    if reply_to_limpio and "@" in reply_to_limpio:
        mensaje["Reply-To"] = reply_to_limpio
    mensaje.set_content(cuerpo_texto)
    mensaje.add_alternative(cuerpo_html, subtype="html")

    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=TIMEOUT_NOTIFICACION_SEG) as servidor:
            servidor.login(user, password)
            servidor.send_message(mensaje)
    else:
        with smtplib.SMTP(host, port, timeout=TIMEOUT_NOTIFICACION_SEG) as servidor:
            servidor.ehlo()
            servidor.starttls()
            servidor.ehlo()
            servidor.login(user, password)
            servidor.send_message(mensaje)
    return True


def _enviar_via_webhook(
    *,
    webhook_url: str,
    webhook_secret: str,
    uid: str,
    email: str,
    nombre: str,
    nota: str,
    token_aprobar: str,
    token_rechazar: str,
    asunto: str,
    reply_to: str,
    http_client: httpx.Client | None = None,
) -> bool:
    uid_limpio = _limpiar_linea_header(uid, 120)
    email_limpio = _limpiar_linea_header(email, 160)
    nombre_limpio = _limpiar_linea_header(nombre, 80) or "Docente"
    nota_limpia = _limpiar_linea_header(nota, 300)
    tok_aprobar = _limpiar_linea_header(token_aprobar, 4096)
    tok_rechazar = _limpiar_linea_header(token_rechazar, 4096)
    asunto_limpio = _limpiar_linea_header(asunto, 200)
    reply_to_limpio = _limpiar_linea_header(reply_to, 160)

    ts = str(int(time.time()))
    secreto_limpio = str(webhook_secret or "").strip()
    if secreto_limpio:
        mensaje_hmac = f"{ts}.{uid_limpio}.{email_limpio}.{tok_aprobar}.{tok_rechazar}"
        firma = hmac.new(
            secreto_limpio.encode("utf-8"),
            mensaje_hmac.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
    else:
        firma = ""

    carga = {
        "timestamp": ts,
        "signature": firma,
        "uid": uid_limpio,
        "email": email_limpio,
        "nombre": nombre_limpio,
        "nota": nota_limpia,
        "token_aprobar": tok_aprobar,
        "token_rechazar": tok_rechazar,
        "subject": asunto_limpio,
        "reply_to": reply_to_limpio,
    }
    resp = _post_json(
        webhook_url,
        payload=carga,
        headers={"Content-Type": "application/json"},
        http_client=http_client,
    )
    if 200 <= resp.status_code < 300:
        return True
    registrar("docente_notificacion_error", canal="webhook", codigo_http=resp.status_code)
    return False


def _enviar_aviso_telegram_admin(
    *,
    bot_token: str,
    chat_id: str,
    nombre: str,
    email: str,
    nota: str,
    url_aprobar: str,
    url_rechazar: str,
    http_client: httpx.Client | None = None,
) -> bool:
    texto = (
        "📚 Nueva solicitud docente en Apolo Educativo\n"
        f"• Nombre: {nombre}\n"
        f"• Correo: {email or 'Sin correo'}"
    )
    if nota:
        texto += f"\n• Nota: {nota}"
    payload = {
        "chat_id": chat_id,
        "text": texto,
        "reply_markup": {
            "inline_keyboard": [
                [
                    {"text": "✅ Aceptar docente", "url": url_aprobar},
                    {"text": "❌ Rechazar", "url": url_rechazar},
                ]
            ]
        },
    }
    resp = _post_json(
        f"https://api.telegram.org/bot{bot_token}/sendMessage",
        payload=payload,
        headers={"Content-Type": "application/json"},
        http_client=http_client,
    )
    if 200 <= resp.status_code < 300:
        return True
    registrar("docente_notificacion_error", canal="telegram", codigo_http=resp.status_code)
    return False


def enviar_solicitud_aprobacion_docente(
    *,
    uid: str,
    email: str,
    nombre: str,
    nota: str = "",
    base_url: str | None = None,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Envía al creador una notificación con enlaces firmados para aceptar o rechazar al docente."""
    uid_limpio = _limpiar_linea_header(uid, 120)
    email_limpio = _limpiar_linea_header(email, 160).lower()
    nombre_limpio = _limpiar_linea_header(nombre, 80) or "Docente"
    nota_limpia = _limpiar_linea_header(nota, 300)

    base = (
        (base_url or "").strip()
        or _leer_opcion("PUBLIC_APP_URL", "https://apolo-educativo.vercel.app")
    ).rstrip("/")
    destinatario = seguridad.obtener_correo_admin_docente()

    tok_aprobar = seguridad.emitir_token_decision_docente(
        uid=uid_limpio,
        email=email_limpio,
        nombre=nombre_limpio,
        decision="aprobado",
        nota=nota_limpia,
    )
    tok_rechazar = seguridad.emitir_token_decision_docente(
        uid=uid_limpio,
        email=email_limpio,
        nombre=nombre_limpio,
        decision="rechazado",
        nota=nota_limpia,
    )
    url_aprobar = f"{base}/api/docentes/decidir?token={quote(tok_aprobar, safe='')}"
    url_rechazar = f"{base}/api/docentes/decidir?token={quote(tok_rechazar, safe='')}"

    asunto, cuerpo_html, cuerpo_texto = _construir_correo_aprobacion(
        uid=uid_limpio,
        email=email_limpio,
        nombre=nombre_limpio,
        nota=nota_limpia,
        url_aprobar=url_aprobar,
        url_rechazar=url_rechazar,
    )

    enviado = False
    canal = "ninguno"

    # 1) Resend API
    resend_api_key = _leer_opcion("RESEND_API_KEY", "")
    if not enviado and resend_api_key:
        from_email = _leer_opcion("RESEND_FROM_EMAIL", "Apolo Educativo <onboarding@resend.dev>")
        try:
            if _enviar_via_resend(
                api_key=resend_api_key,
                from_email=from_email,
                destinatario=destinatario,
                reply_to=email_limpio,
                asunto=asunto,
                cuerpo_html=cuerpo_html,
                cuerpo_texto=cuerpo_texto,
                http_client=http_client,
            ):
                enviado = True
                canal = "resend"
        except Exception as exc:
            registrar("docente_notificacion_error", canal="resend", detalle=exc.__class__.__name__)

    # 2) SMTP SSL / STARTTLS
    smtp_user = _leer_opcion("SMTP_USER", "")
    smtp_pass = _leer_opcion("SMTP_PASS", "")
    if not enviado and smtp_user and smtp_pass:
        smtp_host = _leer_opcion("SMTP_HOST", "smtp.gmail.com")
        smtp_port = _leer_puerto_smtp()
        try:
            if _enviar_via_smtp(
                host=smtp_host,
                port=smtp_port,
                user=smtp_user,
                password=smtp_pass,
                destinatario=destinatario,
                reply_to=email_limpio,
                asunto=asunto,
                cuerpo_html=cuerpo_html,
                cuerpo_texto=cuerpo_texto,
            ):
                enviado = True
                canal = "smtp"
        except Exception as exc:
            registrar("docente_notificacion_error", canal="smtp", detalle=exc.__class__.__name__)

    # 3) Webhook de correo (ej. Google Apps Script) con firma HMAC-SHA256
    webhook_url = _leer_opcion("APOLO_MAIL_WEBHOOK_URL", "")
    if not enviado and webhook_url:
        webhook_secret = _leer_opcion("APOLO_MAIL_WEBHOOK_SECRET", "")
        try:
            if _enviar_via_webhook(
                webhook_url=webhook_url,
                webhook_secret=webhook_secret,
                uid=uid_limpio,
                email=email_limpio,
                nombre=nombre_limpio,
                nota=nota_limpia,
                token_aprobar=tok_aprobar,
                token_rechazar=tok_rechazar,
                asunto=asunto,
                reply_to=email_limpio,
                http_client=http_client,
            ):
                enviado = True
                canal = "webhook"
        except Exception as exc:
            registrar("docente_notificacion_error", canal="webhook", detalle=exc.__class__.__name__)

    # 4) Aviso adicional en Telegram al creador si está configurado
    tg_token = _leer_opcion("TELEGRAM_BOT_TOKEN", "")
    tg_admin_chat = _leer_opcion("TELEGRAM_ADMIN_CHAT_ID", "")
    if tg_token and tg_admin_chat:
        try:
            if _enviar_aviso_telegram_admin(
                bot_token=tg_token,
                chat_id=tg_admin_chat,
                nombre=nombre_limpio,
                email=email_limpio,
                nota=nota_limpia,
                url_aprobar=url_aprobar,
                url_rechazar=url_rechazar,
                http_client=http_client,
            ):
                if not enviado:
                    enviado = True
                    canal = "telegram"
        except Exception as exc:
            registrar("docente_notificacion_error", canal="telegram", detalle=exc.__class__.__name__)

    registrar(
        "docente_notificacion_resultado",
        uid=uid_limpio,
        enviado=enviado,
        canal=canal,
        destinatario=destinatario,
    )
    return {
        "enviado": enviado,
        "canal": canal,
        "destinatario": destinatario,
        "url_aprobar": url_aprobar,
        "url_rechazar": url_rechazar,
    }
