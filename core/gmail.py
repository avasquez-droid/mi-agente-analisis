"""Lectura de un buzón de Gmail (SOLO LECTURA) para el agente comercial.

Pensado para leer un correo distinto del que está conectado en Claude (p. ej. el buzón donde copian las
propuestas de otras áreas). Usa la API de Gmail con el permiso `gmail.readonly`: no puede enviar,
borrar, mover ni marcar correos.

Credenciales (fuera del repositorio):
  GMAIL_TOKEN_FILE  ruta del token de la cuenta autorizada (lo crea adapters/mcp/gmail_autorizar.py).
                    Por defecto privado/gmail_token.json (ignorado por Git).
  GMAIL_TOKEN_JSON  alternativa: el contenido del token (secreto del hosting, p. ej. Cloud Run).
"""
from __future__ import annotations

import base64
import html
import os
import re
from pathlib import Path

from . import conocimiento as kb

ALCANCE = ["https://www.googleapis.com/auth/gmail.readonly"]
CABECERAS = ["From", "To", "Cc", "Date", "Subject"]
MAX_CUERPO = 20000            # caracteres por mensaje devueltos a Claude


class GmailError(Exception):
    pass


def ruta_token() -> Path:
    return Path(os.environ.get("GMAIL_TOKEN_FILE") or kb.RAIZ / "privado" / "gmail_token.json")


def servicio():
    """Cliente de la API de Gmail con el token guardado (se renueva solo con el refresh token)."""
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
    except ImportError as e:
        raise GmailError("Faltan dependencias: pip install -r adapters/mcp/requirements-gmail.txt") from e
    contenido = os.environ.get("GMAIL_TOKEN_JSON", "").strip()       # token como secreto (p. ej. Cloud Run)
    ruta = ruta_token()
    if contenido:
        import json
        cred = Credentials.from_authorized_user_info(json.loads(contenido), ALCANCE)
        ruta = None
    elif ruta.exists():
        cred = Credentials.from_authorized_user_file(str(ruta), ALCANCE)
    else:
        raise GmailError(f"No hay token de Gmail en {ruta}. Ejecute adapters/mcp/gmail_autorizar.py con la cuenta a leer.")
    if set(cred.scopes or []) - set(ALCANCE):
        raise GmailError("El token tiene más permisos que gmail.readonly: vuelva a autorizar con gmail_autorizar.py.")
    if not cred.valid:
        if cred.expired and cred.refresh_token:
            cred.refresh(Request())
            if ruta is not None:
                try:                                  # en algunos servidores el archivo es de solo lectura
                    ruta.write_text(cred.to_json(), encoding="utf-8")
                    os.chmod(ruta, 0o600)
                except OSError:
                    pass
        else:
            raise GmailError("El token de Gmail no es válido: vuelva a autorizar con gmail_autorizar.py.")
    return build("gmail", "v1", credentials=cred, cache_discovery=False)


# ----------------------------------------------------------------- utilidades puras (con pruebas)
def _cabeceras(payload: dict) -> dict:
    return {h["name"]: h["value"] for h in (payload or {}).get("headers", []) if h.get("name") in CABECERAS}


def _decodificar(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")


def _html_a_texto(texto: str) -> str:
    texto = re.sub(r"(?is)<(script|style).*?</\1>", "", texto)
    texto = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", texto)
    texto = html.unescape(re.sub(r"<[^>]+>", "", texto)).replace("\xa0", " ")
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", texto)).strip()


def cuerpo_texto(payload: dict) -> str:
    """Texto del mensaje: text/plain si existe; si no, el HTML convertido a texto."""
    planos, htmls = [], []

    def recorrer(parte):
        tipo = parte.get("mimeType", "")
        data = (parte.get("body") or {}).get("data")
        if data and not (parte.get("filename") or ""):
            (planos if tipo == "text/plain" else htmls if tipo == "text/html" else []).append(_decodificar(data))
        for sub in parte.get("parts", []) or []:
            recorrer(sub)

    recorrer(payload or {})
    texto = "\n".join(planos).strip() or _html_a_texto("\n".join(htmls))
    return texto[:MAX_CUERPO] + ("\n[… recortado]" if len(texto) > MAX_CUERPO else "")


def adjuntos(payload: dict) -> list[dict]:
    salida = []

    def recorrer(parte):
        if parte.get("filename"):
            salida.append({"nombre": parte["filename"], "tipo": parte.get("mimeType"),
                           "tamano": (parte.get("body") or {}).get("size")})
        for sub in parte.get("parts", []) or []:
            recorrer(sub)

    recorrer(payload or {})
    return salida


def resumen_mensaje(msg: dict, con_cuerpo: bool = False) -> dict:
    c = _cabeceras(msg.get("payload"))
    r = {"id": msg.get("id"), "de": c.get("From"), "para": c.get("To"), "cc": c.get("Cc"),
         "fecha": c.get("Date"), "asunto": c.get("Subject"), "extracto": html.unescape(msg.get("snippet", ""))}
    if con_cuerpo:
        r["cuerpo"] = cuerpo_texto(msg.get("payload"))
        r["adjuntos"] = adjuntos(msg.get("payload"))
    return r


# ----------------------------------------------------------------- consultas
def cuenta(svc=None) -> str:
    svc = svc or servicio()
    return svc.users().getProfile(userId="me").execute().get("emailAddress", "")


def buscar(consulta: str, maximo: int = 20, svc=None) -> list[dict]:
    """Hilos que cumplen la búsqueda (sintaxis de Gmail), con el último mensaje de cada uno."""
    svc = svc or servicio()
    maximo = max(1, min(int(maximo), 50))
    hilos = svc.users().threads().list(userId="me", q=consulta, maxResults=maximo).execute().get("threads", [])
    salida = []
    for h in hilos:
        t = svc.users().threads().get(userId="me", id=h["id"], format="metadata",
                                      metadataHeaders=CABECERAS).execute()
        mensajes = t.get("messages", [])
        if not mensajes:
            continue
        primero, ultimo = resumen_mensaje(mensajes[0]), resumen_mensaje(mensajes[-1])
        salida.append({"id_hilo": h["id"], "asunto": primero["asunto"], "enviado_por": primero["de"],
                       "para": primero["para"], "cc": primero["cc"], "fecha": primero["fecha"],
                       "mensajes": len(mensajes), "ultimo_de": ultimo["de"], "ultima_fecha": ultimo["fecha"],
                       "extracto": ultimo["extracto"]})
    return salida


def leer_hilo(id_hilo: str, svc=None) -> dict:
    svc = svc or servicio()
    t = svc.users().threads().get(userId="me", id=id_hilo, format="full").execute()
    return {"id_hilo": id_hilo, "mensajes": [resumen_mensaje(m, con_cuerpo=True) for m in t.get("messages", [])]}


def consulta_propuestas_en_copia(dias: int = 30) -> str:
    """Hilos con «propuesta» en el ASUNTO donde el buzón está en copia (no basta con mencionarla en el texto)."""
    return f"cc:me subject:(propuesta OR propuestas) newer_than:{max(1, int(dias))}d -in:sent"


def _fecha(valor: str | None):
    from email.utils import parsedate_to_datetime
    try:
        return parsedate_to_datetime(valor) if valor else None
    except (TypeError, ValueError):
        return None


def propuestas_nuevas(dias: int = 30, maximo: int = 30, svc=None) -> list[dict]:
    """Propuestas NUEVAS: hilos con «propuesta» en el asunto, con el buzón en copia, cuyo PRIMER mensaje se
    envió dentro del periodo (no hilos antiguos que solo recibieron una respuesta reciente), más recientes
    primero. `respondida` indica si alguien de fuera de Census escribió después del envío."""
    from datetime import datetime, timedelta, timezone
    desde = datetime.now(timezone.utc) - timedelta(days=max(1, int(dias)))
    salida = []
    for h in buscar(consulta_propuestas_en_copia(dias), maximo, svc):
        inicio = _fecha(h["fecha"])
        if inicio is None or inicio < desde:
            continue
        dominio = (re.search(r"@([\w.-]+)", h.get("enviado_por") or "") or [None, ""])[1].lower()
        ultimo = (re.search(r"@([\w.-]+)", h.get("ultimo_de") or "") or [None, ""])[1].lower()
        h["respondida"] = h["mensajes"] > 1 and bool(ultimo) and ultimo != dominio
        salida.append(h)
    return sorted(salida, key=lambda h: _fecha(h["fecha"]), reverse=True)
