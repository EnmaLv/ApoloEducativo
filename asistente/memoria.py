"""Persistencia híbrida para Apolo Educativo: Cloud Firestore REST + SQLite/RAM.

Diseñado para entornos Vercel Serverless sin dependencias pesadas (`grpcio` ni
`firebase-admin`). Usa exclusivamente `httpx`, `PyJWT`/`cryptography` (si existe
cuenta de servicio), `sqlite3` en `config.DIR_DATOS` y un respaldo en memoria
RAM thread-safe como última red de seguridad.
"""

from __future__ import annotations

import base64
import copy
import json
import math
import re
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from . import config, seguridad

try:
    import jwt as _pyjwt
except ImportError:  # pragma: no cover - PyJWT está en requirements.txt
    _pyjwt = None  # type: ignore[assignment]


TIMEOUT_FIRESTORE_SEG = 4.0
URL_TOKEN_GOOGLE = "https://oauth2.googleapis.com/token"
URL_FIREBASE_SIGNUP_ANONIMO = "https://identitytoolkit.googleapis.com/v1/accounts:signUp"
SCOPE_FIRESTORE = "https://www.googleapis.com/auth/datastore"
MARGEN_RENOVACION_TOKEN_SEG = 300  # Renovar 5 minutos antes de expirar
MARGEN_RENOVACION_ANON_SEG = 120  # Renovar 2 minutos antes de expirar
TTL_CACHE_GUIAS_REMOTAS_SEG = 5.0

MEDALLAS_POR_ESTRELLAS: tuple[tuple[int, str], ...] = (
    (1, "🌟 Primera Chispa"),
    (3, "🚀 Explorador Constante"),
    (5, "🧩 Maestro Paso a Paso"),
    (10, "🏆 Superestrella Apolo"),
)

_CAMPOS_ESTADO_TUTOR = (
    "paso_actual",
    "total_pasos",
    "esperando_confirmacion",
    "tema_actual",
)


class ErrorFirestore(RuntimeError):
    """Error controlado al comunicarse o autenticarse con Cloud Firestore REST."""


def _ahora_iso() -> str:
    """Devuelve la fecha/hora actual en UTC con formato ISO-8601."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sanitizar_id_doc(valor: str) -> str:
    """Convierte un identificador en una clave segura para Firestore y SQLite."""
    limpio = str(valor or "").strip()
    if not limpio:
        return "anonimo"
    seguro = re.sub(r"[^a-zA-Z0-9_.-]+", "_", limpio).strip("._-")
    if not seguro or seguro in (".", ".."):
        return "anonimo"
    return seguro[:120]


def _normalizar_rol(rol: str) -> str:
    """Unifica nombres de rol al formato interno en español."""
    limpio = str(rol or "").strip().lower()
    if limpio in ("user", "usuario", "estudiante", "nino", "niño"):
        return "usuario"
    if limpio in ("assistant", "asistente", "tutor", "bot"):
        return "asistente"
    if limpio in ("aviso", "system", "sistema"):
        return "aviso"
    return limpio or "usuario"


def _estado_por_defecto(uid: str) -> dict[str, Any]:
    """Genera el estado inicial limpio para un estudiante nuevo."""
    return {
        "uid": uid,
        "nombre": "",
        "rol": "estudiante",
        "estrellas": 0,
        "medallas": [],
        "guia_activa": None,
        "paso_actual": 0,
        "total_pasos": 0,
        "esperando_confirmacion": False,
        "tema_actual": "",
        "actualizado_en": _ahora_iso(),
    }


def _documento_a_estado(uid: str, doc: dict[str, Any] | None) -> dict[str, Any]:
    """Convierte un documento de sesión (Firestore/SQLite) al dict plano de estado."""
    base = _estado_por_defecto(uid)
    if not isinstance(doc, dict):
        return base

    tutor = doc.get("estado_tutor") if isinstance(doc.get("estado_tutor"), dict) else {}

    base["uid"] = str(doc.get("uid") or uid)
    base["nombre"] = str(doc.get("nombre") or "")
    base["rol"] = str(doc.get("rol") or "estudiante")
    try:
        base["estrellas"] = max(0, int(doc.get("estrellas", 0)))
    except (TypeError, ValueError):
        base["estrellas"] = 0

    medallas_brutas = doc.get("medallas")
    if isinstance(medallas_brutas, list):
        base["medallas"] = [str(m) for m in medallas_brutas if str(m).strip()]

    guia = doc.get("guia_activa")
    base["guia_activa"] = str(guia).strip() if guia else None

    for campo in ("paso_actual", "total_pasos"):
        fuente = tutor[campo] if campo in tutor else doc.get(campo, 0)
        try:
            base[campo] = max(0, int(fuente or 0))
        except (TypeError, ValueError):
            base[campo] = 0

    fuente_esp = (
        tutor["esperando_confirmacion"]
        if "esperando_confirmacion" in tutor
        else doc.get("esperando_confirmacion", False)
    )
    base["esperando_confirmacion"] = bool(fuente_esp)

    fuente_tema = tutor["tema_actual"] if "tema_actual" in tutor else doc.get("tema_actual", "")
    base["tema_actual"] = str(fuente_tema or "")

    actualizado = doc.get("actualizado_en")
    base["actualizado_en"] = str(actualizado) if actualizado else _ahora_iso()
    return base


def _estado_y_mensajes_a_documento(
    estado: dict[str, Any],
    mensajes: list[dict[str, Any]],
) -> dict[str, Any]:
    """Serializa estado y mensajes al esquema de documento `{prefijo}_sesiones/{uid}`."""
    return {
        "uid": str(estado.get("uid") or ""),
        "nombre": str(estado.get("nombre") or ""),
        "rol": str(estado.get("rol") or "estudiante"),
        "estrellas": max(0, int(estado.get("estrellas") or 0)),
        "medallas": list(estado.get("medallas") or []),
        "guia_activa": estado.get("guia_activa") or None,
        "estado_tutor": {
            "paso_actual": max(0, int(estado.get("paso_actual") or 0)),
            "total_pasos": max(0, int(estado.get("total_pasos") or 0)),
            "esperando_confirmacion": bool(estado.get("esperando_confirmacion", False)),
            "tema_actual": str(estado.get("tema_actual") or ""),
        },
        "mensajes": list(mensajes),
        "actualizado_en": str(estado.get("actualizado_en") or _ahora_iso()),
    }


def _cargar_cuenta_servicio(bruto: str) -> dict[str, Any] | None:
    """Parsea JSON de cuenta de servicio desde texto plano o base64 sin exponer secretos."""
    texto = str(bruto or "").strip()
    if not texto:
        return None
    candidatos = [texto]
    if not texto.startswith("{"):
        try:
            decodificado = base64.b64decode(texto, validate=False).decode("utf-8").strip()
            if decodificado.startswith("{"):
                candidatos.insert(0, decodificado)
        except Exception:
            pass

    for candidato in candidatos:
        try:
            datos = json.loads(candidato)
        except json.JSONDecodeError:
            continue
        if isinstance(datos, dict) and datos.get("client_email") and datos.get("private_key"):
            return datos
    return None


def _calcular_medallas(estrellas: int, existentes: list[str]) -> tuple[list[str], str | None]:
    """Desbloquea medallas automáticas según el total de estrellas."""
    resultado = list(existentes)
    vistas = set(resultado)
    nueva: str | None = None
    for umbral, nombre in MEDALLAS_POR_ESTRELLAS:
        if estrellas >= umbral and nombre not in vistas:
            resultado.append(nombre)
            vistas.add(nombre)
            nueva = nombre
    return resultado, nueva


class ClienteFirestoreREST:
    """Cliente ultraligero para Cloud Firestore v1 REST sobre `httpx`.

    Soporta autenticación con Service Account JWT (`RS256` -> OAuth2 token
    cacheado) o con `id_token` Firebase / `FIREBASE_WEB_API_KEY`.
    """

    def __init__(
        self,
        project_id: str | None = None,
        service_account_json: str | None = None,
        web_api_key: str | None = None,
        id_token: str | None = None,
        collection_prefix: str | None = None,
        timeout: float = TIMEOUT_FIRESTORE_SEG,
    ) -> None:
        self.project_id = (
            config.FIREBASE_PROJECT_ID if project_id is None else project_id
        ).strip()
        sa_bruto = (
            config.FIREBASE_SERVICE_ACCOUNT_JSON
            if service_account_json is None
            else service_account_json
        )
        self._service_account = _cargar_cuenta_servicio(sa_bruto)
        self._web_api_key = (
            config.FIREBASE_WEB_API_KEY if web_api_key is None else web_api_key
        ).strip()
        self._id_token_defecto = (id_token or "").strip()
        self.collection_prefix = (
            config.FIRESTORE_COLLECTION_PREFIX
            if collection_prefix is None
            else collection_prefix
        ).strip() or "apolo_educativo"
        self.timeout = float(timeout)

        self._token_lock = threading.Lock()
        self._access_token: str = ""
        self._token_expira_en: float = 0.0
        self._anon_id_token: str = ""
        self._anon_expira_en: float = 0.0
        self._sin_permiso_anonimo: bool = False
        self._http = httpx.Client(
            timeout=self.timeout,
            limits=httpx.Limits(max_keepalive_connections=10, max_connections=20),
        )

    def cerrar(self) -> None:
        """Cierra el pool HTTP persistente de forma segura."""
        try:
            self._http.close()
        except Exception:
            pass

    @property
    def url_base(self) -> str:
        """URL raíz de la API REST de documentos de Firestore."""
        return (
            f"https://firestore.googleapis.com/v1/projects/{self.project_id}"
            f"/databases/(default)/documents"
        )

    @property
    def esta_configurado(self) -> bool:
        """Indica si existe un `project_id` configurado para intentar Firestore."""
        return bool(self.project_id)

    @property
    def tiene_cuenta_servicio(self) -> bool:
        """Indica si se cargó correctamente una cuenta de servicio válida."""
        return self._service_account is not None

    @property
    def tiene_credencial_autenticada(self) -> bool:
        """Indica si existe cuenta de servicio o `id_token` autenticado para Firestore."""
        return self.tiene_cuenta_servicio or bool(self._id_token_defecto)

    def _tiene_auth_efectiva(self, id_token: str | None = None) -> bool:
        return self.tiene_cuenta_servicio or bool((id_token or self._id_token_defecto or "").strip())

    def _verificar_permiso_antes_de_red(
        self,
        coleccion: str,
        id_token: str | None = None,
        *,
        escritura: bool = False,
        listado: bool = False,
    ) -> None:
        """Evita viajes HTTP redundantes cuando faltan credenciales para la colección."""
        if self._tiene_auth_efectiva(id_token):
            return
        if (
            coleccion.endswith("_sesiones")
            or coleccion.endswith("_ratelimit")
            or coleccion.endswith("_docentes")
        ):
            raise ErrorFirestore("Firestore requiere credencial autenticada para esta operación.")
        if coleccion.endswith("_guias") or coleccion.endswith("_mochilas"):
            if escritura:
                raise ErrorFirestore(
                    "Firestore requiere credencial autenticada para escribir en esta colección."
                )
            if self._web_api_key:
                return
            raise ErrorFirestore(
                "Falta FIREBASE_WEB_API_KEY o credencial autenticada para leer esta colección."
            )
        if self._sin_permiso_anonimo:
            raise ErrorFirestore("Firestore requiere credencial autenticada para esta operación.")

    def _marcar_si_prohibido(
        self,
        status_code: int,
        id_token: str | None = None,
        coleccion: str = "",
    ) -> None:
        if (
            coleccion.endswith("_guias")
            or coleccion.endswith("_mochilas")
            or coleccion.endswith("_docentes")
        ):
            return
        if status_code in (401, 403) and not self._tiene_auth_efectiva(id_token):
            self._sin_permiso_anonimo = True

    def obtener_id_token_anonimo(self) -> str:
        """Obtiene y cachea en RAM un idToken anónimo de Firebase Auth (uso exclusivo de mochilas)."""
        ahora = time.time()
        with self._token_lock:
            if (
                self._anon_id_token
                and ahora < (self._anon_expira_en - MARGEN_RENOVACION_ANON_SEG)
            ):
                return self._anon_id_token

            if not self._web_api_key:
                raise ErrorFirestore(
                    "Falta FIREBASE_WEB_API_KEY para autenticar sesión anónima en Firebase."
                )

            try:
                resp = self._http.post(
                    f"{URL_FIREBASE_SIGNUP_ANONIMO}?key={self._web_api_key}",
                    json={"returnSecureToken": True},
                )
                if resp.status_code >= 400:
                    raise ErrorFirestore(
                        f"Firebase Auth anónimo rechazó la solicitud (HTTP {resp.status_code})."
                    )
                carga = resp.json()
            except ErrorFirestore:
                raise
            except (httpx.HTTPError, ValueError) as exc:
                raise ErrorFirestore(
                    f"Error de red al obtener token anónimo de Firebase: {exc.__class__.__name__}"
                ) from exc

            token = str(carga.get("idToken") or "").strip()
            if not token:
                raise ErrorFirestore("Respuesta de Firebase Auth anónimo sin idToken.")
            try:
                expires_in = int(carga.get("expiresIn") or 3600)
            except (TypeError, ValueError):
                expires_in = 3600
            self._anon_id_token = token
            self._anon_expira_en = ahora + max(60, expires_in)
            return self._anon_id_token

    def nombre_coleccion(self, sufijo: str) -> str:
        """Construye el nombre de colección prefijado (ej. `apolo_educativo_sesiones`)."""
        limpio = sufijo.strip().strip("_")
        return f"{self.collection_prefix}_{limpio}"

    # --- Conversores Python <-> Formato tipado Firestore ---------------------

    @classmethod
    def python_a_firestore(cls, valor: Any) -> dict[str, Any]:
        """Convierte un valor Python al objeto tipado esperado por Firestore REST."""
        if valor is None:
            return {"nullValue": None}
        # bool debe evaluarse antes que int porque bool hereda de int en Python
        if isinstance(valor, bool):
            return {"booleanValue": valor}
        if isinstance(valor, int):
            return {"integerValue": str(valor)}
        if isinstance(valor, float):
            if math.isnan(valor) or math.isinf(valor):
                return {"nullValue": None}
            return {"doubleValue": valor}
        if isinstance(valor, str):
            return {"stringValue": valor}
        if isinstance(valor, datetime):
            dt = valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)
            return {"timestampValue": dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")}
        if isinstance(valor, bytes):
            return {"bytesValue": base64.b64encode(valor).decode("ascii")}
        if isinstance(valor, (list, tuple)):
            if not valor:
                return {"arrayValue": {}}
            return {"arrayValue": {"values": [cls.python_a_firestore(v) for v in valor]}}
        if isinstance(valor, dict):
            if not valor:
                return {"mapValue": {}}
            return {"mapValue": {"fields": cls.dict_a_campos_firestore(valor)}}
        return {"stringValue": str(valor)}

    @classmethod
    def firestore_a_python(cls, valor_fs: Any) -> Any:
        """Convierte un valor tipado de Firestore REST a tipos nativos de Python."""
        if not isinstance(valor_fs, dict):
            return valor_fs
        if "nullValue" in valor_fs:
            return None
        if "booleanValue" in valor_fs:
            return bool(valor_fs["booleanValue"])
        if "integerValue" in valor_fs:
            try:
                return int(valor_fs["integerValue"])
            except (TypeError, ValueError):
                return 0
        if "doubleValue" in valor_fs:
            try:
                return float(valor_fs["doubleValue"])
            except (TypeError, ValueError):
                return 0.0
        if "stringValue" in valor_fs:
            return str(valor_fs["stringValue"])
        if "timestampValue" in valor_fs:
            return str(valor_fs["timestampValue"])
        if "referenceValue" in valor_fs:
            return str(valor_fs["referenceValue"])
        if "bytesValue" in valor_fs:
            bruto = str(valor_fs["bytesValue"])
            try:
                return base64.b64decode(bruto)
            except Exception:
                return bruto
        if "geoPointValue" in valor_fs:
            return copy.deepcopy(valor_fs["geoPointValue"])
        if "arrayValue" in valor_fs:
            contenedor = valor_fs.get("arrayValue") or {}
            elementos = contenedor.get("values") or []
            return [cls.firestore_a_python(item) for item in elementos]
        if "mapValue" in valor_fs:
            contenedor = valor_fs.get("mapValue") or {}
            campos = contenedor.get("fields") or {}
            return {str(k): cls.firestore_a_python(v) for k, v in campos.items()}
        return None

    @classmethod
    def dict_a_campos_firestore(cls, datos: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """Convierte un diccionario Python al mapa `fields` de un documento Firestore."""
        return {str(k): cls.python_a_firestore(v) for k, v in datos.items()}

    @classmethod
    def documento_a_dict(cls, documento: dict[str, Any]) -> dict[str, Any]:
        """Extrae y decodifica el objeto `fields` de una respuesta de documento Firestore."""
        if not isinstance(documento, dict):
            return {}
        campos = documento.get("fields")
        if not isinstance(campos, dict):
            return {}
        return {str(k): cls.firestore_a_python(v) for k, v in campos.items()}

    # --- Autenticación OAuth2 (Service Account) / Bearer / API key -----------

    def _obtener_access_token(self) -> str:
        """Firma un JWT RS256 e intercambia un access_token OAuth2 cacheado en memoria."""
        if self._service_account is None:
            raise ErrorFirestore("No hay cuenta de servicio configurada para Firestore.")
        if _pyjwt is None:
            raise ErrorFirestore("PyJWT no está instalado para firmar tokens de cuenta de servicio.")

        ahora = time.time()
        with self._token_lock:
            if (
                self._access_token
                and ahora < (self._token_expira_en - MARGEN_RENOVACION_TOKEN_SEG)
            ):
                return self._access_token

            token_uri = str(self._service_account.get("token_uri") or URL_TOKEN_GOOGLE)
            iat = int(ahora)
            exp = iat + 3600
            claims = {
                "iss": self._service_account["client_email"],
                "sub": self._service_account["client_email"],
                "aud": token_uri,
                "iat": iat,
                "exp": exp,
                "scope": SCOPE_FIRESTORE,
            }
            try:
                asercion = _pyjwt.encode(
                    claims,
                    self._service_account["private_key"],
                    algorithm="RS256",
                )
            except Exception as exc:
                raise ErrorFirestore(f"No se pudo firmar JWT de servicio: {exc.__class__.__name__}") from exc

            try:
                resp = self._http.post(
                    token_uri,
                    data={
                        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                        "assertion": asercion,
                    },
                )
                if resp.status_code >= 400:
                    raise ErrorFirestore(f"OAuth2 rechazó la credencial (HTTP {resp.status_code}).")
                carga = resp.json()
            except ErrorFirestore:
                raise
            except (httpx.HTTPError, ValueError) as exc:
                raise ErrorFirestore(f"Error de red al obtener token OAuth2: {exc.__class__.__name__}") from exc

            token = str(carga.get("access_token") or "")
            if not token:
                raise ErrorFirestore("Respuesta OAuth2 sin access_token.")
            expires_in = int(carga.get("expires_in") or 3600)
            self._access_token = token
            self._token_expira_en = ahora + max(60, expires_in)
            return self._access_token

    def _preparar_auth(self, id_token: str | None = None) -> tuple[dict[str, str], dict[str, str]]:
        """Construye cabeceras Authorization y parámetros query (`key=...`)."""
        cabeceras: dict[str, str] = {"Accept": "application/json"}
        params: dict[str, str] = {}

        token_usuario = (id_token or self._id_token_defecto or "").strip()
        if self._service_account is not None:
            cabeceras["Authorization"] = f"Bearer {self._obtener_access_token()}"
        elif token_usuario:
            cabeceras["Authorization"] = f"Bearer {token_usuario}"

        if self._web_api_key and self._service_account is None:
            params["key"] = self._web_api_key

        return cabeceras, params

    # --- Operaciones REST sobre documentos -----------------------------------

    def _url_documento(self, coleccion: str, doc_id: str) -> str:
        return f"{self.url_base}/{coleccion}/{_sanitizar_id_doc(doc_id)}"

    def obtener_documento(
        self,
        coleccion: str,
        doc_id: str,
        id_token: str | None = None,
    ) -> dict[str, Any] | None:
        """Lee un documento de Firestore; retorna `None` si no existe (HTTP 404)."""
        if not self.esta_configurado:
            raise ErrorFirestore("FIREBASE_PROJECT_ID no está configurado.")
        self._verificar_permiso_antes_de_red(
            coleccion,
            id_token=id_token,
            escritura=False,
            listado=False,
        )
        cabeceras, params = self._preparar_auth(id_token=id_token)
        try:
            resp = self._http.get(
                self._url_documento(coleccion, doc_id),
                headers=cabeceras,
                params=params,
            )
        except httpx.HTTPError as exc:
            raise ErrorFirestore(f"Error de red al leer Firestore: {exc.__class__.__name__}") from exc

        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            self._marcar_si_prohibido(resp.status_code, id_token=id_token, coleccion=coleccion)
            raise ErrorFirestore(f"Firestore devolvió HTTP {resp.status_code} al leer documento.")
        try:
            return self.documento_a_dict(resp.json())
        except ValueError as exc:
            raise ErrorFirestore("Respuesta JSON inválida desde Firestore.") from exc

    def guardar_documento(
        self,
        coleccion: str,
        doc_id: str,
        datos: dict[str, Any],
        id_token: str | None = None,
        merge: bool = False,
    ) -> dict[str, Any]:
        """Crea o actualiza un documento en Firestore mediante PATCH REST."""
        if not self.esta_configurado:
            raise ErrorFirestore("FIREBASE_PROJECT_ID no está configurado.")
        self._verificar_permiso_antes_de_red(coleccion, id_token=id_token, escritura=True)
        cabeceras, params = self._preparar_auth(id_token=id_token)
        cabeceras["Content-Type"] = "application/json"

        parametros: list[tuple[str, str]] = list(params.items())
        if merge:
            for clave in datos.keys():
                parametros.append(("updateMask.fieldPaths", str(clave)))

        cuerpo = {"fields": self.dict_a_campos_firestore(datos)}
        try:
            resp = self._http.patch(
                self._url_documento(coleccion, doc_id),
                headers=cabeceras,
                params=parametros,
                json=cuerpo,
            )
        except httpx.HTTPError as exc:
            raise ErrorFirestore(f"Error de red al escribir Firestore: {exc.__class__.__name__}") from exc

        if resp.status_code >= 400:
            self._marcar_si_prohibido(resp.status_code, id_token=id_token, coleccion=coleccion)
            raise ErrorFirestore(f"Firestore devolvió HTTP {resp.status_code} al guardar documento.")
        try:
            decodificado = self.documento_a_dict(resp.json())
            return decodificado if decodificado else copy.deepcopy(datos)
        except ValueError:
            return copy.deepcopy(datos)

    def listar_documentos(
        self,
        coleccion: str,
        limite: int = 20,
        id_token: str | None = None,
    ) -> list[dict[str, Any]]:
        """Lista documentos de una colección hasta `limite` elementos."""
        if not self.esta_configurado:
            raise ErrorFirestore("FIREBASE_PROJECT_ID no está configurado.")
        self._verificar_permiso_antes_de_red(
            coleccion,
            id_token=id_token,
            escritura=False,
            listado=False,
        )
        cabeceras, params = self._preparar_auth(id_token=id_token)
        params["pageSize"] = str(max(1, min(100, int(limite))))
        try:
            resp = self._http.get(
                f"{self.url_base}/{coleccion}",
                headers=cabeceras,
                params=params,
            )
        except httpx.HTTPError as exc:
            raise ErrorFirestore(f"Error de red al listar Firestore: {exc.__class__.__name__}") from exc

        if resp.status_code == 404:
            return []
        if resp.status_code >= 400:
            self._marcar_si_prohibido(resp.status_code, id_token=id_token, coleccion=coleccion)
            raise ErrorFirestore(f"Firestore devolvió HTTP {resp.status_code} al listar colección.")
        try:
            carga = resp.json()
        except ValueError as exc:
            raise ErrorFirestore("Respuesta JSON inválida al listar Firestore.") from exc

        docs = carga.get("documents") or []
        resultado: list[dict[str, Any]] = []
        for doc in docs:
            if not isinstance(doc, dict):
                continue
            item = self.documento_a_dict(doc)
            if "id" not in item and isinstance(doc.get("name"), str):
                item["id"] = doc["name"].rsplit("/", 1)[-1]
            resultado.append(item)
        return resultado

    def eliminar_documento(
        self,
        coleccion: str,
        doc_id: str,
        id_token: str | None = None,
    ) -> bool:
        """Elimina un documento de Firestore; retorna `True` si no hubo error."""
        if not self.esta_configurado:
            raise ErrorFirestore("FIREBASE_PROJECT_ID no está configurado.")
        self._verificar_permiso_antes_de_red(coleccion, id_token=id_token, escritura=True)
        cabeceras, params = self._preparar_auth(id_token=id_token)
        try:
            resp = self._http.delete(
                self._url_documento(coleccion, doc_id),
                headers=cabeceras,
                params=params,
            )
        except httpx.HTTPError as exc:
            raise ErrorFirestore(f"Error de red al eliminar en Firestore: {exc.__class__.__name__}") from exc

        if resp.status_code in (200, 204, 404):
            return True
        self._marcar_si_prohibido(resp.status_code, id_token=id_token, coleccion=coleccion)
        raise ErrorFirestore(f"Firestore devolvió HTTP {resp.status_code} al eliminar documento.")


class _AlmacenLocal:
    """Almacenamiento local SQLite en `DIR_DATOS` con respaldo transparente en RAM."""

    def __init__(self, ruta_sqlite: Path | str) -> None:
        self.ruta = Path(ruta_sqlite)
        self._lock = threading.RLock()
        self._sqlite_disponible = False
        self._ram_sesiones: dict[str, dict[str, Any]] = {}
        self._ram_guias: dict[str, dict[str, Any]] = {}
        self._ram_docentes: dict[str, dict[str, Any]] = {}
        self._ram_ratelimit: dict[str, list[float]] = {}
        self._inicializar_sqlite()

    def _abrir(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.ruta), timeout=5.0, check_same_thread=False)
        con.row_factory = sqlite3.Row
        return con

    def _inicializar_sqlite(self) -> None:
        try:
            self.ruta.parent.mkdir(parents=True, exist_ok=True)
            with closing(self._abrir()) as con, con:
                try:
                    con.execute("PRAGMA journal_mode=WAL")
                except sqlite3.Error:
                    pass
                con.execute(
                    """CREATE TABLE IF NOT EXISTS sesiones (
                        uid            TEXT PRIMARY KEY,
                        estado_json    TEXT NOT NULL,
                        mensajes_json  TEXT NOT NULL,
                        actualizado_en TEXT NOT NULL
                    )"""
                )
                con.execute(
                    """CREATE TABLE IF NOT EXISTS guias (
                        id             TEXT PRIMARY KEY,
                        datos_json     TEXT NOT NULL,
                        actualizado_en TEXT NOT NULL
                    )"""
                )
                con.execute(
                    """CREATE TABLE IF NOT EXISTS docentes (
                        uid            TEXT PRIMARY KEY,
                        datos_json     TEXT NOT NULL,
                        actualizado_en TEXT NOT NULL
                    )"""
                )
                con.execute(
                    """CREATE TABLE IF NOT EXISTS ratelimit (
                        clave          TEXT PRIMARY KEY,
                        eventos_json   TEXT NOT NULL,
                        actualizado_en REAL NOT NULL
                    )"""
                )
            self._sqlite_disponible = True
        except (OSError, sqlite3.Error):
            self._sqlite_disponible = False

    def leer_sesion(self, uid: str) -> dict[str, Any] | None:
        clave = _sanitizar_id_doc(uid)
        with self._lock:
            if self._sqlite_disponible:
                try:
                    with closing(self._abrir()) as con:
                        fila = con.execute(
                            "SELECT estado_json, mensajes_json, actualizado_en "
                            "FROM sesiones WHERE uid = ?",
                            (clave,),
                        ).fetchone()
                    if fila is None:
                        return None
                    estado = json.loads(fila["estado_json"])
                    mensajes = json.loads(fila["mensajes_json"])
                    return _estado_y_mensajes_a_documento(estado, mensajes)
                except (OSError, sqlite3.Error, json.JSONDecodeError):
                    self._sqlite_disponible = False
            guardado = self._ram_sesiones.get(clave)
            return copy.deepcopy(guardado) if guardado is not None else None

    def guardar_sesion(self, uid: str, doc: dict[str, Any]) -> None:
        clave = _sanitizar_id_doc(uid)
        estado = _documento_a_estado(clave, doc)
        mensajes = list(doc.get("mensajes") or []) if isinstance(doc.get("mensajes"), list) else []
        ahora = str(estado.get("actualizado_en") or _ahora_iso())
        doc_limpio = _estado_y_mensajes_a_documento(estado, mensajes)

        with self._lock:
            # Siempre mantener copia en RAM como respaldo de último recurso
            self._ram_sesiones[clave] = copy.deepcopy(doc_limpio)
            if self._sqlite_disponible:
                try:
                    with closing(self._abrir()) as con, con:
                        con.execute(
                            """INSERT INTO sesiones (uid, estado_json, mensajes_json, actualizado_en)
                               VALUES (?, ?, ?, ?)
                               ON CONFLICT(uid) DO UPDATE SET
                                   estado_json = excluded.estado_json,
                                   mensajes_json = excluded.mensajes_json,
                                   actualizado_en = excluded.actualizado_en""",
                            (
                                clave,
                                json.dumps(estado, ensure_ascii=False),
                                json.dumps(mensajes, ensure_ascii=False),
                                ahora,
                            ),
                        )
                except (OSError, sqlite3.Error):
                    self._sqlite_disponible = False

    def guardar_guia(self, guia: dict[str, Any]) -> dict[str, Any]:
        guia_id = _sanitizar_id_doc(str(guia.get("id") or ""))
        copia = copy.deepcopy(guia)
        copia["id"] = guia_id
        ahora = _ahora_iso()
        with self._lock:
            self._ram_guias[guia_id] = copy.deepcopy(copia)
            if self._sqlite_disponible:
                try:
                    with closing(self._abrir()) as con, con:
                        con.execute(
                            """INSERT INTO guias (id, datos_json, actualizado_en)
                               VALUES (?, ?, ?)
                               ON CONFLICT(id) DO UPDATE SET
                                   datos_json = excluded.datos_json,
                                   actualizado_en = excluded.actualizado_en""",
                            (guia_id, json.dumps(copia, ensure_ascii=False), ahora),
                        )
                except (OSError, sqlite3.Error):
                    self._sqlite_disponible = False
        return copy.deepcopy(copia)

    def leer_guia(self, guia_id: str) -> dict[str, Any] | None:
        clave = _sanitizar_id_doc(guia_id)
        with self._lock:
            if self._sqlite_disponible:
                try:
                    with closing(self._abrir()) as con:
                        fila = con.execute(
                            "SELECT datos_json FROM guias WHERE id = ?",
                            (clave,),
                        ).fetchone()
                    if fila is None:
                        return None
                    return json.loads(fila["datos_json"])
                except (OSError, sqlite3.Error, json.JSONDecodeError):
                    self._sqlite_disponible = False
            guardada = self._ram_guias.get(clave)
            return copy.deepcopy(guardada) if guardada is not None else None

    def listar_guias(self, limite: int = 20) -> list[dict[str, Any]]:
        tope = max(1, int(limite))
        with self._lock:
            if self._sqlite_disponible:
                try:
                    with closing(self._abrir()) as con:
                        filas = con.execute(
                            "SELECT datos_json FROM guias ORDER BY actualizado_en DESC LIMIT ?",
                            (tope,),
                        ).fetchall()
                    return [json.loads(f["datos_json"]) for f in filas]
                except (OSError, sqlite3.Error, json.JSONDecodeError):
                    self._sqlite_disponible = False
            valores = list(reversed(list(self._ram_guias.values())))
            return [copy.deepcopy(g) for g in valores[:tope]]

    def guardar_docente(self, uid: str, datos: dict[str, Any]) -> dict[str, Any]:
        clave = _sanitizar_id_doc(uid)
        copia = copy.deepcopy(datos)
        copia["uid"] = clave
        ahora = str(copia.get("actualizado_en") or _ahora_iso())
        with self._lock:
            self._ram_docentes[clave] = copy.deepcopy(copia)
            if self._sqlite_disponible:
                try:
                    with closing(self._abrir()) as con, con:
                        con.execute(
                            """INSERT INTO docentes (uid, datos_json, actualizado_en)
                               VALUES (?, ?, ?)
                               ON CONFLICT(uid) DO UPDATE SET
                                   datos_json = excluded.datos_json,
                                   actualizado_en = excluded.actualizado_en""",
                            (clave, json.dumps(copia, ensure_ascii=False), ahora),
                        )
                except (OSError, sqlite3.Error):
                    self._sqlite_disponible = False
        return copy.deepcopy(copia)

    def leer_docente(self, uid: str) -> dict[str, Any] | None:
        clave = _sanitizar_id_doc(uid)
        with self._lock:
            if self._sqlite_disponible:
                try:
                    with closing(self._abrir()) as con:
                        fila = con.execute(
                            "SELECT datos_json FROM docentes WHERE uid = ?",
                            (clave,),
                        ).fetchone()
                    if fila is None:
                        return None
                    return json.loads(fila["datos_json"])
                except (OSError, sqlite3.Error, json.JSONDecodeError):
                    self._sqlite_disponible = False
            guardado = self._ram_docentes.get(clave)
            return copy.deepcopy(guardado) if guardado is not None else None

    def listar_docentes(self, limite: int = 50) -> list[dict[str, Any]]:
        tope = max(1, int(limite))
        with self._lock:
            if self._sqlite_disponible:
                try:
                    with closing(self._abrir()) as con:
                        filas = con.execute(
                            "SELECT datos_json FROM docentes ORDER BY actualizado_en DESC LIMIT ?",
                            (tope,),
                        ).fetchall()
                    return [json.loads(f["datos_json"]) for f in filas]
                except (OSError, sqlite3.Error, json.JSONDecodeError):
                    self._sqlite_disponible = False
            valores = list(self._ram_docentes.values())
            valores.sort(key=lambda d: str(d.get("actualizado_en") or ""), reverse=True)
            return [copy.deepcopy(d) for d in valores[:tope]]

    def leer_eventos_tasa(self, clave: str) -> list[float]:
        clave_seg = _sanitizar_id_doc(clave)
        with self._lock:
            if self._sqlite_disponible:
                try:
                    with closing(self._abrir()) as con:
                        fila = con.execute(
                            "SELECT eventos_json FROM ratelimit WHERE clave = ?",
                            (clave_seg,),
                        ).fetchone()
                    if fila is None:
                        return []
                    datos = json.loads(fila["eventos_json"])
                    return [float(x) for x in datos if isinstance(x, (int, float))]
                except (OSError, sqlite3.Error, json.JSONDecodeError):
                    self._sqlite_disponible = False
            return list(self._ram_ratelimit.get(clave_seg, []))

    def guardar_eventos_tasa(self, clave: str, eventos: list[float], ahora: float) -> None:
        clave_seg = _sanitizar_id_doc(clave)
        limpios = [float(x) for x in eventos]
        with self._lock:
            self._ram_ratelimit[clave_seg] = list(limpios)
            if self._sqlite_disponible:
                try:
                    with closing(self._abrir()) as con, con:
                        con.execute(
                            """INSERT INTO ratelimit (clave, eventos_json, actualizado_en)
                               VALUES (?, ?, ?)
                               ON CONFLICT(clave) DO UPDATE SET
                                   eventos_json = excluded.eventos_json,
                                   actualizado_en = excluded.actualizado_en""",
                            (clave_seg, json.dumps(limpios), float(ahora)),
                        )
                except (OSError, sqlite3.Error):
                    self._sqlite_disponible = False


class MemoriaEducativa:
    """Gestor unificado de sesiones, estrellas, historial, guías y rate-limit.

    Usa Cloud Firestore REST cuando `FIREBASE_PROJECT_ID` está configurado y
    mantiene respaldo transparente en SQLite (`config.DIR_DATOS / memoria_educativa.db`)
    y memoria RAM si no hay red, vence el timeout o faltan credenciales cloud.
    """

    def __init__(
        self,
        ruta_sqlite: Path | str | None = None,
        cliente_firestore: ClienteFirestoreREST | None = None,
        usar_firestore: bool | None = None,
        max_mensajes: int | None = None,
    ) -> None:
        self._lock = threading.RLock()
        ruta = Path(ruta_sqlite) if ruta_sqlite is not None else (config.DIR_DATOS / "memoria_educativa.db")
        self._local = _AlmacenLocal(ruta)
        self.firestore = cliente_firestore if cliente_firestore is not None else ClienteFirestoreREST()
        if usar_firestore is None:
            if cliente_firestore is not None:
                self.usar_firestore = self.firestore.esta_configurado
                self.usar_firestore_publico = self.firestore.esta_configurado
            else:
                self.usar_firestore = (
                    self.firestore.esta_configurado
                    and self.firestore.tiene_credencial_autenticada
                )
                self.usar_firestore_publico = self.firestore.esta_configurado and (
                    self.firestore.tiene_credencial_autenticada
                    or bool(self.firestore._web_api_key)
                )
        else:
            self.usar_firestore = bool(usar_firestore)
            self.usar_firestore_publico = bool(usar_firestore)
        self.max_mensajes = max(1, int(max_mensajes if max_mensajes is not None else config.MAX_MENSAJES))

        self._col_sesiones = self.firestore.nombre_coleccion("sesiones")
        self._col_guias = self.firestore.nombre_coleccion("guias")
        self._col_ratelimit = self.firestore.nombre_coleccion("ratelimit")
        self._col_mochilas = self.firestore.nombre_coleccion("mochilas")
        self._col_docentes = self.firestore.nombre_coleccion("docentes")
        self._cache_guias_remotas: list[dict[str, Any]] | None = None
        self._cache_guias_ts: float = 0.0
        self._cache_guias_limite: int = 0

    # --- Helpers internos de lectura/escritura híbrida -----------------------

    def _cargar_doc_sesion(self, uid: str) -> dict[str, Any]:
        clave = _sanitizar_id_doc(uid)
        if self.usar_firestore:
            try:
                remoto = self.firestore.obtener_documento(self._col_sesiones, clave)
                if remoto is not None:
                    self._local.guardar_sesion(clave, remoto)
                    return remoto
            except ErrorFirestore:
                pass

        local = self._local.leer_sesion(clave)
        if local is not None:
            return local
        return _estado_y_mensajes_a_documento(_estado_por_defecto(clave), [])

    def _guardar_doc_sesion(self, uid: str, doc: dict[str, Any]) -> None:
        clave = _sanitizar_id_doc(uid)
        doc["uid"] = clave
        doc["actualizado_en"] = _ahora_iso()
        self._local.guardar_sesion(clave, doc)
        if self.usar_firestore:
            try:
                self.firestore.guardar_documento(self._col_sesiones, clave, doc)
            except ErrorFirestore:
                pass

    # --- API pública de estado, progreso e historial -------------------------

    def obtener_estado_usuario(self, uid: str) -> dict[str, Any]:
        """Devuelve el estado actual del estudiante inicializado con valores por defecto."""
        clave = _sanitizar_id_doc(uid)
        with self._lock:
            doc = self._cargar_doc_sesion(clave)
            return _documento_a_estado(clave, doc)

    @staticmethod
    def _aplicar_cambios_estado(estado: dict[str, Any], cambios: dict[str, Any] | None) -> None:
        if not isinstance(cambios, dict):
            return
        tutor_extra = cambios.get("estado_tutor")
        if isinstance(tutor_extra, dict):
            for campo in _CAMPOS_ESTADO_TUTOR:
                if campo in tutor_extra:
                    estado[campo] = tutor_extra[campo]

        for k, v in cambios.items():
            if k == "uid" or k == "estado_tutor":
                continue
            if k == "estrellas":
                try:
                    estado["estrellas"] = max(0, int(v))
                except (TypeError, ValueError):
                    pass
            elif k == "medallas" and isinstance(v, list):
                estado["medallas"] = [str(m) for m in v if str(m).strip()]
            elif k in ("paso_actual", "total_pasos"):
                try:
                    estado[k] = max(0, int(v or 0))
                except (TypeError, ValueError):
                    pass
            elif k == "esperando_confirmacion":
                estado["esperando_confirmacion"] = bool(v)
            elif k == "guia_activa":
                estado["guia_activa"] = str(v).strip() if v else None
            elif k in ("tema_actual", "nombre", "rol"):
                estado[k] = str(v or "")

    def obtener_sesion_completa(
        self,
        uid: str,
        limite_historial: int = 12,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Lee estado e historial reciente en una sola operación (evita lecturas duplicadas)."""
        clave = _sanitizar_id_doc(uid)
        tope = max(0, int(limite_historial))
        with self._lock:
            doc = self._cargar_doc_sesion(clave)
            estado = _documento_a_estado(clave, doc)
            if tope <= 0:
                return estado, []
            mensajes = doc.get("mensajes") if isinstance(doc.get("mensajes"), list) else []
            recientes = [copy.deepcopy(m) for m in mensajes[-tope:] if isinstance(m, dict)]
            return estado, recientes

    def registrar_turno_completo(
        self,
        uid: str,
        *,
        cambios_estado: dict[str, Any] | None = None,
        sumar_estrellas: int = 0,
        mensajes_nuevos: list[dict[str, Any]] | None = None,
    ) -> tuple[dict[str, Any], str | None]:
        """Persiste estrellas, estado y mensajes de un turno en una sola lectura y escritura."""
        clave = _sanitizar_id_doc(uid)
        incremento = max(0, int(sumar_estrellas or 0))
        with self._lock:
            doc = self._cargar_doc_sesion(clave)
            estado = _documento_a_estado(clave, doc)
            mensajes = list(doc.get("mensajes") or []) if isinstance(doc.get("mensajes"), list) else []

            nueva_medalla: str | None = None
            if incremento > 0:
                total = max(0, int(estado["estrellas"]) + incremento)
                medallas, nueva_medalla = _calcular_medallas(total, list(estado["medallas"]))
                estado["estrellas"] = total
                estado["medallas"] = medallas

            self._aplicar_cambios_estado(estado, cambios_estado)

            if mensajes_nuevos:
                ahora_turno = _ahora_iso()
                for item in mensajes_nuevos:
                    if not isinstance(item, dict):
                        continue
                    contenido = str(item.get("texto") or "").strip()
                    if not contenido:
                        continue
                    turno: dict[str, Any] = {
                        "rol": _normalizar_rol(str(item.get("rol") or "usuario")),
                        "texto": contenido,
                        "via": str(item.get("via") or "pwa").strip() or "pwa",
                        "cuando": ahora_turno,
                    }
                    meta = item.get("meta")
                    if isinstance(meta, dict):
                        if "paso" in meta and meta["paso"] is not None:
                            turno["paso"] = meta["paso"]
                        for mk, mv in meta.items():
                            if mk not in turno and (isinstance(mv, (str, int, float, bool)) or mv is None):
                                turno[mk] = mv
                    mensajes.append(turno)
                if len(mensajes) > self.max_mensajes:
                    mensajes = mensajes[-self.max_mensajes :]

            estado["actualizado_en"] = _ahora_iso()
            nuevo_doc = _estado_y_mensajes_a_documento(estado, mensajes)
            self._guardar_doc_sesion(clave, nuevo_doc)
            return _documento_a_estado(clave, nuevo_doc), nueva_medalla

    def guardar_estado_usuario(self, uid: str, cambios: dict[str, Any]) -> dict[str, Any]:
        """Actualiza y persiste los campos indicados en el estado del estudiante."""
        clave = _sanitizar_id_doc(uid)
        with self._lock:
            doc = self._cargar_doc_sesion(clave)
            estado = _documento_a_estado(clave, doc)
            mensajes = list(doc.get("mensajes") or []) if isinstance(doc.get("mensajes"), list) else []

            self._aplicar_cambios_estado(estado, cambios)

            estado["actualizado_en"] = _ahora_iso()
            nuevo_doc = _estado_y_mensajes_a_documento(estado, mensajes)
            self._guardar_doc_sesion(clave, nuevo_doc)
            return _documento_a_estado(clave, nuevo_doc)

    def sumar_estrella(self, uid: str, cantidad: int = 1, motivo: str = "") -> dict[str, Any]:
        """Incrementa las estrellas del estudiante y desbloquea medallas automáticas."""
        _ = motivo  # Reservado para trazabilidad futura sin contaminar el documento
        clave = _sanitizar_id_doc(uid)
        incremento = max(0, int(cantidad))
        with self._lock:
            doc = self._cargar_doc_sesion(clave)
            estado = _documento_a_estado(clave, doc)
            mensajes = list(doc.get("mensajes") or []) if isinstance(doc.get("mensajes"), list) else []

            total = max(0, int(estado["estrellas"]) + incremento)
            medallas, nueva_medalla = _calcular_medallas(total, list(estado["medallas"]))

            estado["estrellas"] = total
            estado["medallas"] = medallas
            estado["actualizado_en"] = _ahora_iso()

            nuevo_doc = _estado_y_mensajes_a_documento(estado, mensajes)
            self._guardar_doc_sesion(clave, nuevo_doc)
            return {
                "estrellas": total,
                "medallas": medallas,
                "nueva_medalla": nueva_medalla,
            }

    def agregar_mensaje(
        self,
        uid: str,
        rol: str,
        texto: str,
        via: str = "pwa",
        meta: dict[str, Any] | None = None,
    ) -> None:
        """Agrega un turno al historial del usuario truncando a `config.MAX_MENSAJES`."""
        clave = _sanitizar_id_doc(uid)
        contenido = str(texto or "").strip()
        if not contenido:
            return

        turno: dict[str, Any] = {
            "rol": _normalizar_rol(rol),
            "texto": contenido,
            "via": str(via or "pwa").strip() or "pwa",
            "cuando": _ahora_iso(),
        }
        if isinstance(meta, dict):
            if "paso" in meta and meta["paso"] is not None:
                turno["paso"] = meta["paso"]
            for k, v in meta.items():
                if k not in turno and (isinstance(v, (str, int, float, bool)) or v is None):
                    turno[k] = v

        with self._lock:
            doc = self._cargar_doc_sesion(clave)
            estado = _documento_a_estado(clave, doc)
            mensajes = list(doc.get("mensajes") or []) if isinstance(doc.get("mensajes"), list) else []
            mensajes.append(turno)
            if len(mensajes) > self.max_mensajes:
                mensajes = mensajes[-self.max_mensajes :]
            estado["actualizado_en"] = _ahora_iso()
            nuevo_doc = _estado_y_mensajes_a_documento(estado, mensajes)
            self._guardar_doc_sesion(clave, nuevo_doc)

    def obtener_historial(self, uid: str, limite: int = 12) -> list[dict[str, Any]]:
        """Devuelve los últimos `limite` turnos en orden cronológico (compatibles con `llm.py`)."""
        clave = _sanitizar_id_doc(uid)
        tope = int(limite)
        if tope <= 0:
            return []
        with self._lock:
            doc = self._cargar_doc_sesion(clave)
            mensajes = doc.get("mensajes") if isinstance(doc.get("mensajes"), list) else []
            recientes = mensajes[-tope:]
            return [copy.deepcopy(m) for m in recientes if isinstance(m, dict)]

    def limpiar_conversacion(self, uid: str, conservar_estrellas: bool = True) -> dict[str, Any]:
        """Reinicia mensajes y progreso de la guía actual conservando las estrellas por defecto."""
        clave = _sanitizar_id_doc(uid)
        with self._lock:
            doc = self._cargar_doc_sesion(clave)
            estado = _documento_a_estado(clave, doc)

            estado["guia_activa"] = None
            estado["paso_actual"] = 0
            estado["total_pasos"] = 0
            estado["esperando_confirmacion"] = False
            estado["tema_actual"] = ""
            if not conservar_estrellas:
                estado["estrellas"] = 0
                estado["medallas"] = []
            estado["actualizado_en"] = _ahora_iso()

            nuevo_doc = _estado_y_mensajes_a_documento(estado, [])
            self._guardar_doc_sesion(clave, nuevo_doc)
            return _documento_a_estado(clave, nuevo_doc)

    # --- API pública de guías personalizadas ---------------------------------

    def guardar_guia_personalizada(
        self,
        guia: dict[str, Any],
        *,
        id_token: str | None = None,
        exigir_nube: bool = False,
    ) -> dict[str, Any]:
        """Persiste una guía personalizada en almacenamiento local y Cloud Firestore."""
        if not isinstance(guia, dict) or not str(guia.get("id") or "").strip():
            raise ValueError("La guía debe ser un diccionario con un campo 'id' válido.")
        copia = copy.deepcopy(guia)
        copia["id"] = _sanitizar_id_doc(str(copia["id"]))
        with self._lock:
            guardada = self._local.guardar_guia(copia)
            self._cache_guias_remotas = None
            if self.usar_firestore or self.usar_firestore_publico:
                tiene_auth = (
                    self.firestore._tiene_auth_efectiva(id_token)
                    if hasattr(self.firestore, "_tiene_auth_efectiva")
                    else bool(id_token or getattr(self.firestore, "tiene_credencial_autenticada", True))
                )
                if tiene_auth:
                    try:
                        self.firestore.guardar_documento(
                            self._col_guias,
                            guardada["id"],
                            guardada,
                            id_token=id_token,
                        )
                    except ErrorFirestore:
                        if exigir_nube:
                            raise
                elif exigir_nube:
                    raise ErrorFirestore(
                        "Falta token de Google OAuth 2.0 vigente para persistir la guía en Cloud Firestore."
                    )
            return guardada

    def obtener_guia_personalizada(self, guia_id: str) -> dict[str, Any] | None:
        """Recupera una guía personalizada por su `id` desde almacenamiento local o Cloud Firestore."""
        clave = _sanitizar_id_doc(guia_id)
        with self._lock:
            if self.usar_firestore:
                try:
                    remota = self.firestore.obtener_documento(self._col_guias, clave)
                    if remota is not None:
                        self._local.guardar_guia(remota)
                        return remota
                except ErrorFirestore:
                    pass
                return self._local.leer_guia(clave)

            local = self._local.leer_guia(clave)
            if local is not None:
                return local

            if self.usar_firestore_publico:
                try:
                    remota = self.firestore.obtener_documento(self._col_guias, clave)
                    if remota is not None:
                        self._local.guardar_guia(remota)
                        return remota
                except ErrorFirestore:
                    pass
            return None

    def listar_guias_personalizadas(self, limite: int = 20) -> list[dict[str, Any]]:
        """Lista hasta `limite` guías personalizadas creadas por docentes o familias."""
        tope = max(1, int(limite))
        combinadas: dict[str, dict[str, Any]] = {}
        with self._lock:
            if self.usar_firestore or self.usar_firestore_publico:
                remotas: list[dict[str, Any]] | None = None
                desde_cache = False
                ahora_mono = time.monotonic()
                if (
                    not self.usar_firestore
                    and self._cache_guias_remotas is not None
                    and (ahora_mono - self._cache_guias_ts) < TTL_CACHE_GUIAS_REMOTAS_SEG
                    and tope <= self._cache_guias_limite
                ):
                    remotas = [copy.deepcopy(g) for g in self._cache_guias_remotas]
                    desde_cache = True
                else:
                    try:
                        remotas = self.firestore.listar_documentos(self._col_guias, limite=tope)
                        if not self.usar_firestore:
                            self._cache_guias_remotas = [copy.deepcopy(g) for g in remotas]
                            self._cache_guias_ts = ahora_mono
                            self._cache_guias_limite = tope
                    except ErrorFirestore:
                        remotas = None

                if remotas:
                    for g in remotas:
                        if not isinstance(g, dict):
                            continue
                        gid = str(g.get("id") or "").strip()
                        if gid:
                            combinadas[gid] = g
                            if not desde_cache:
                                self._local.guardar_guia(g)

            for g in self._local.listar_guias(limite=tope):
                gid = str(g.get("id") or "").strip()
                if gid and gid not in combinadas:
                    combinadas[gid] = g

        lista = list(combinadas.values())
        if any(isinstance(g.get("creada_en"), str) and g.get("creada_en") for g in lista):
            lista.sort(key=lambda g: str(g.get("creada_en") or ""), reverse=True)
        return lista[:tope]

    # --- API pública de códigos cortos de mochila ----------------------------

    def guardar_codigo_mochila(self, codigo: str, pase: str) -> None:
        """Persiste un código corto `AP-XXXX` asociado a su pase JWT en local y Cloud Firestore."""
        codigo_limpio = str(codigo or "").strip().upper()
        pase_limpio = str(pase or "").strip()
        if not codigo_limpio or not pase_limpio:
            return
        self.guardar_estado_usuario(
            f"mochila_{codigo_limpio}",
            {
                "nombre": "Mochila",
                "rol": "mochila",
                "tema_actual": pase_limpio,
            },
        )
        if self.usar_firestore or self.usar_firestore_publico:
            try:
                token_escritura: str | None = None
                if not self.firestore.tiene_credencial_autenticada:
                    token_escritura = self.firestore.obtener_id_token_anonimo()
                self.firestore.guardar_documento(
                    self._col_mochilas,
                    codigo_limpio,
                    {
                        "codigo": codigo_limpio,
                        "pase": pase_limpio,
                        "creado_en": _ahora_iso(),
                    },
                    id_token=token_escritura,
                )
            except ErrorFirestore:
                pass

    def obtener_pase_mochila(self, codigo: str) -> str | None:
        """Recupera el pase JWT de un código corto `AP-XXXX` desde caché local o Cloud Firestore."""
        codigo_limpio = str(codigo or "").strip().upper()
        if not codigo_limpio:
            return None
        registro_local = self.obtener_estado_usuario(f"mochila_{codigo_limpio}")
        pase_local = str(registro_local.get("tema_actual") or "").strip()
        if pase_local:
            return pase_local

        if self.usar_firestore or self.usar_firestore_publico:
            try:
                remoto = self.firestore.obtener_documento(self._col_mochilas, codigo_limpio)
                if isinstance(remoto, dict):
                    pase_remoto = str(remoto.get("pase") or "").strip()
                    if pase_remoto:
                        self.guardar_estado_usuario(
                            f"mochila_{codigo_limpio}",
                            {
                                "nombre": "Mochila",
                                "rol": "mochila",
                                "tema_actual": pase_remoto,
                            },
                        )
                        return pase_remoto
            except ErrorFirestore:
                pass
        return None

    # --- API pública de solicitudes y aprobación docente ---------------------

    @staticmethod
    def _validar_registro_docente(
        doc: dict[str, Any] | None,
        uid_esperado: str | None = None,
    ) -> dict[str, Any] | None:
        """Verifica la firma criptográfica `certificado_servidor` y consistencia del estado."""
        if not isinstance(doc, dict):
            return None
        clave_esperada = _sanitizar_id_doc(
            uid_esperado if uid_esperado is not None else str(doc.get("uid") or "")
        )
        cert = doc.get("certificado_servidor")
        if not isinstance(cert, str) or not cert.strip():
            return None
        claims = seguridad.verificar_certificado_docente(cert, uid_esperado=clave_esperada)
        if claims is None:
            return None
        estado_doc = str(doc.get("estado") or "").strip().lower()
        estado_cert = str(claims.get("estado") or "").strip().lower()
        if not estado_doc or estado_doc != estado_cert:
            return None
        copia = copy.deepcopy(doc)
        copia["uid"] = clave_esperada
        copia["estado"] = estado_cert
        return copia

    def _tiene_auth_docentes(self, id_token: str | None = None) -> bool:
        """True si existe cuenta de servicio o `id_token` autenticado para operar en `_docentes`."""
        if hasattr(self.firestore, "_tiene_auth_efectiva"):
            return bool(self.firestore._tiene_auth_efectiva(id_token))
        return bool(
            getattr(self.firestore, "tiene_cuenta_servicio", False)
            or (id_token or getattr(self.firestore, "_id_token_defecto", "") or "").strip()
        )

    def obtener_solicitud_docente(
        self,
        uid: str,
        *,
        id_token: str | None = None,
    ) -> dict[str, Any] | None:
        """Consulta el estado verificado de una solicitud docente (Firestore primero, luego local)."""
        clave = _sanitizar_id_doc(uid)
        token_limpio = (id_token or "").strip() or None
        with self._lock:
            if (self.usar_firestore or self.usar_firestore_publico) and self._tiene_auth_docentes(
                token_limpio
            ):
                try:
                    remoto = self.firestore.obtener_documento(
                        self._col_docentes,
                        clave,
                        id_token=token_limpio,
                    )
                    if remoto is not None:
                        valido = self._validar_registro_docente(remoto, uid_esperado=clave)
                        if valido is not None:
                            self._local.guardar_docente(clave, valido)
                            return valido
                        return None
                except ErrorFirestore:
                    pass
            local = self._local.leer_docente(clave)
            return self._validar_registro_docente(local, uid_esperado=clave)

    def guardar_solicitud_docente(
        self,
        *,
        uid: str,
        email: str,
        nombre: str,
        estado: str,
        nota: str = "",
        decidido_por: str = "",
        id_token: str | None = None,
    ) -> dict[str, Any]:
        """Persiste y firma criptográficamente una solicitud o decisión docente en local y Firestore."""
        clave = _sanitizar_id_doc(uid)
        estado_limpio = str(estado or "").strip().lower()
        if estado_limpio not in ("pendiente", "aprobado", "rechazado"):
            raise ValueError(f"Estado de solicitud docente inválido: {estado_limpio!r}")

        email_limpio = str(email or "").replace("\r", "").replace("\n", "").strip()[:160]
        nombre_limpio = (str(nombre or "Docente").strip()[:80] or "Docente")
        nota_limpia = str(nota or "").strip()[:300]
        decidido_por_limpio = str(decidido_por or "").strip().lower()[:160]
        token_escritura = (id_token or "").strip() or None

        with self._lock:
            previo = self._local.leer_docente(clave)
            if (
                previo is None
                and (self.usar_firestore or self.usar_firestore_publico)
                and self._tiene_auth_docentes(token_escritura)
            ):
                try:
                    previo_remoto = self.firestore.obtener_documento(
                        self._col_docentes,
                        clave,
                        id_token=token_escritura,
                    )
                    if isinstance(previo_remoto, dict):
                        previo = previo_remoto
                except ErrorFirestore:
                    pass

            ahora = _ahora_iso()
            solicitado_en = (
                str(previo.get("solicitado_en") or "").strip()
                if isinstance(previo, dict) and str(previo.get("solicitado_en") or "").strip()
                else ahora
            )
            certificado = seguridad.emitir_certificado_docente(
                uid=clave,
                email=email_limpio,
                nombre=nombre_limpio,
                estado=estado_limpio,
                decidido_por=decidido_por_limpio,
            )

            doc: dict[str, Any] = {
                "uid": clave,
                "email": email_limpio,
                "nombre": nombre_limpio,
                "estado": estado_limpio,
                "certificado_servidor": certificado,
                "nota": nota_limpia,
                "solicitado_en": solicitado_en,
                "actualizado_en": ahora,
            }
            if decidido_por_limpio:
                doc["decidido_por"] = decidido_por_limpio

            self._local.guardar_docente(clave, doc)

            if (self.usar_firestore or self.usar_firestore_publico) and self._tiene_auth_docentes(
                token_escritura
            ):
                try:
                    self.firestore.guardar_documento(
                        self._col_docentes,
                        clave,
                        doc,
                        id_token=token_escritura,
                    )
                except ErrorFirestore:
                    pass

            return copy.deepcopy(doc)

    def docente_esta_aprobado(
        self,
        uid: str,
        email: str | None = None,
        *,
        id_token: str | None = None,
    ) -> bool:
        """Devuelve True si el usuario es el creador administrador o tiene aprobación docente válida."""
        if seguridad.es_correo_admin_docente(email):
            return True
        reg = self.obtener_solicitud_docente(uid, id_token=id_token)
        return bool(reg and reg.get("estado") == "aprobado")

    def listar_solicitudes_docentes(
        self,
        *,
        limite: int = 50,
        id_token_admin: str | None = None,
    ) -> list[dict[str, Any]]:
        """Lista solicitudes docentes verificadas priorizando las pendientes y más recientes."""
        tope = max(1, min(100, int(limite)))
        combinadas: dict[str, dict[str, Any]] = {}

        with self._lock:
            puede_listar_nube = (self.usar_firestore or self.usar_firestore_publico) and (
                bool((id_token_admin or "").strip()) or self.firestore.tiene_credencial_autenticada
            )
            if puede_listar_nube:
                try:
                    remotas = self.firestore.listar_documentos(
                        self._col_docentes,
                        limite=tope,
                        id_token=id_token_admin,
                    )
                    for item in remotas:
                        if not isinstance(item, dict):
                            continue
                        uid_raw = str(item.get("uid") or item.get("id") or "").strip()
                        if not uid_raw:
                            continue
                        valido = self._validar_registro_docente(item, uid_esperado=uid_raw)
                        if valido is not None:
                            combinadas[valido["uid"]] = valido
                            self._local.guardar_docente(valido["uid"], valido)
                except ErrorFirestore:
                    pass

            for item in self._local.listar_docentes(limite=tope):
                uid_raw = str(item.get("uid") or "").strip()
                if not uid_raw:
                    continue
                clave = _sanitizar_id_doc(uid_raw)
                if clave in combinadas:
                    continue
                valido = self._validar_registro_docente(item, uid_esperado=clave)
                if valido is not None:
                    combinadas[valido["uid"]] = valido

        lista = list(combinadas.values())
        lista.sort(key=lambda r: str(r.get("actualizado_en") or ""), reverse=True)
        lista.sort(key=lambda r: 0 if r.get("estado") == "pendiente" else 1)
        return lista[:tope]

    # --- API pública de rate-limit persistente -------------------------------

    def registrar_evento_tasa(
        self,
        clave: str,
        ventana_seg: int = 60,
        max_eventos: int = 20,
    ) -> tuple[bool, int]:
        """Controla la tasa de peticiones por ventana deslizante.

        Retorna `(permitido, retry_after_seg)`. Si se supera `max_eventos` en los
        últimos `ventana_seg` segundos, devuelve `(False, segundos_de_espera)`.
        """
        clave_seg = _sanitizar_id_doc(clave)
        ventana = max(1, int(ventana_seg))
        tope = max(1, int(max_eventos))
        ahora = time.time()
        limite_inferior = ahora - ventana

        with self._lock:
            eventos: list[float] | None = None
            if self.usar_firestore:
                try:
                    doc = self.firestore.obtener_documento(self._col_ratelimit, clave_seg)
                    if isinstance(doc, dict) and isinstance(doc.get("eventos"), list):
                        eventos = [float(x) for x in doc["eventos"] if isinstance(x, (int, float))]
                except ErrorFirestore:
                    eventos = None

            if eventos is None:
                eventos = self._local.leer_eventos_tasa(clave_seg)

            vigentes = sorted(ts for ts in eventos if ts > limite_inferior)
            if len(vigentes) >= tope:
                restante = (vigentes[0] + ventana) - ahora
                retry_after = max(1, int(math.ceil(restante)))
                self._local.guardar_eventos_tasa(clave_seg, vigentes, ahora)
                return False, retry_after

            vigentes.append(ahora)
            self._local.guardar_eventos_tasa(clave_seg, vigentes, ahora)
            if self.usar_firestore:
                try:
                    self.firestore.guardar_documento(
                        self._col_ratelimit,
                        clave_seg,
                        {
                            "clave": clave_seg,
                            "eventos": vigentes,
                            "actualizado_en": _ahora_iso(),
                        },
                    )
                except ErrorFirestore:
                    pass
            return True, 0


_memoria_lock = threading.Lock()
_memoria_instancia: MemoriaEducativa | None = None


def obtener_memoria() -> MemoriaEducativa:
    """Devuelve la instancia compartida por defecto de `MemoriaEducativa`."""
    global _memoria_instancia
    if _memoria_instancia is None:
        with _memoria_lock:
            if _memoria_instancia is None:
                _memoria_instancia = MemoriaEducativa()
    return _memoria_instancia
