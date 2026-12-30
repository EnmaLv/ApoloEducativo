# Apolo Educativo

Asistente virtual educativo **paso a paso** diseñado para acompañar a niños y
estudiantes con neurodivergencia (TDAH, TEA, dislexia, dificultades de función
ejecutiva, entre otras), disponible como **PWA en Vercel** y **Bot de Telegram**.

## Arquitectura Cloud Serverless

- **API (`api/index.py`)**: FastAPI ejecutándose como función serverless en
  Vercel Python Runtime.
- **PWA (`public/`)**: Interfaz web progresiva accesible, de baja carga
  sensorial, servida de forma estática desde Vercel.
- **Tutor (`asistente/`)**: Lógica educativa, rotación multiclave de Gemini,
  gestión de memoria persistente (Firestore) y adaptadores de canales
  (`asistente/canales/telegram.py`).
- **Configuración (`asistente/config.py`)**: Centralizada mediante variables de
  entorno compatibles con Vercel y desarrollo local (`.env`).

## Estructura del proyecto

```text
api/                 # Punto de entrada FastAPI para Vercel Serverless
asistente/           # Núcleo del tutor, LLM, seguridad, memoria y voz (texto)
  canales/           # Integración con canales externos (Telegram)
  voz/               # Limpieza de texto para lectura accesible en voz alta
public/              # Archivos estáticos de la PWA (HTML, CSS, JS, SW, iconos)
  iconos/            # Iconos de la aplicación web progresiva
tests/               # Pruebas automáticas para entorno cloud
vercel.json          # Enrutamiento Vercel (/api/* -> Python, /* -> public/)
requirements.txt     # Dependencias ultraligeras serverless
.env.example         # Plantilla de variables de entorno sin secretos
```

## Variables de entorno

Copia `.env.example` a `.env` para pruebas locales (el archivo `.env` está
protegido en `.gitignore` y nunca debe subirse al repositorio) o configúralas
en el panel de Vercel:

- `GEMINI_API_KEYS` (o `GEMINI_API_KEY` / `GEMINI_API_KEY_1..N`) y `GEMINI_MODEL`
- `JWT_SECRET`
- `FIREBASE_PROJECT_ID`, `FIREBASE_WEB_API_KEY`, `FIREBASE_AUTH_DOMAIN`,
  `FIREBASE_DATABASE_URL`, `FIRESTORE_COLLECTION_PREFIX`,
  `FIREBASE_SERVICE_ACCOUNT_JSON`
- `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`
- `PUBLIC_APP_URL`

## Desarrollo y pruebas locales

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt pytest
python -c "import asistente.config, asistente.voz.texto; print('OK')"
```

## Origen

Este repositorio conserva el historial base de `AsistenteApolo`, podado de
dependencias de control local de escritorio y aislado sin remotos externos para
evolucionar hacia una plataforma educativa en la nube.
