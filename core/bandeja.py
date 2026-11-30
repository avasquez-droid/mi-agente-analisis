"""Envía las propuestas del correo a la bandeja del CRM (census-tracking-web).

Lee los hilos de Gmail con «propuesta» en el asunto (core.gmail, solo lectura), arma el cuerpo del
contrato v4 — «Contrato de API — Bandeja de propuestas desde el correo» — y lo envía al endpoint del CRM.
El CRM deja cada hilo en una bandeja para que el equipo comercial decida; aquí NO se crea nada en el CRM.

Flujo v4 (sección 7 del contrato):
  1) Se envía el hilo en JSON (con el TEXTO de cada adjunto, sin el archivo).
  2) Después, por cada adjunto, se sube el ARCHIVO ORIGINAL en una llamada aparte (multipart) al
     endpoint `…/propuestas-correo/adjuntos`, para que el equipo lo abra desde el CRM.

El envío es idempotente: se puede correr cada cierto tiempo y el CRM no duplica (identifica el hilo por
`id_hilo` y cada mensaje por su `id` de Gmail; el adjunto por id_hilo+id_mensaje+nombre). Pensado para una
tarea programada en el servidor.

Variables de entorno:
  REV_CORREO_COM   (obligatoria) la clave del endpoint (cabecera X-Api-Key). Nunca en el código.
  REV_CORREO_URL   (opcional) URL del endpoint del hilo; por defecto la del contrato.
  REV_CORREO_ADJ_URL (opcional) URL del endpoint de adjuntos; por defecto, la del hilo + «/adjuntos».
  GMAIL_TOKEN_FILE / GMAIL_TOKEN_JSON   el acceso de solo lectura al buzón (ver core.gmail).

Uso:  python -m core.cli bandeja --dias 14
"""
from __future__ import annotations

import os
import re
from datetime import timezone
from email.utils import getaddresses

from . import gmail

URL_POR_DEFECTO = "https://app.censusconsultores.com.ec/api/comercial/propuestas-correo"
MAX_ENVIO = 5 * 1024 * 1024         # 5 MB por envío del hilo (el CRM responde 413 si se pasa)
MAX_ARCHIVO = 20 * 1024 * 1024      # 20 MB por adjunto (el CRM responde 413 si se pasa)
CENSUS = "censusconsultores.com.ec"

# Correos gratuitos: no identifican a la empresa cliente, así que no se usan para deducir «cliente».
DOMINIOS_GRATUITOS = {"gmail.com", "hotmail.com", "hotmail.es", "outlook.com", "outlook.es", "live.com",
                      "yahoo.com", "yahoo.es", "icloud.com", "aol.com", "protonmail.com", "gmx.com"}

# Tipos que el CRM acepta en el endpoint de adjuntos (sección 7). Los de macros se descartan antes de subir.
EXT_ACEPTADAS = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt", ".png", ".jpg", ".jpeg",
                 ".csv", ".txt"}
EXT_RECHAZADAS = {".xlsm", ".xltm", ".docm", ".dotm", ".pptm", ".potm"}


class BandejaError(Exception):
    pass


# ----------------------------------------------------------------- armado del cuerpo (con pruebas)
def _direcciones(valor: str | None) -> list[str]:
    """Lista de correos de una cabecera To/Cc (descarta los nombres)."""
    return [correo for _, correo in getaddresses([valor or ""]) if correo]


def _una_direccion(valor: str | None) -> str:
    dirs = _direcciones(valor)
    return dirs[0] if dirs else ""


def _dominio(correo: str) -> str:
    return correo.split("@", 1)[1].lower() if "@" in correo else ""


def _iso(valor: str | None) -> str:
    """Fecha de la cabecera (RFC 2822) a ISO 8601 con zona horaria."""
    f = gmail._fecha(valor)
    if f is None:
        return ""
    if f.tzinfo is None:
        f = f.replace(tzinfo=timezone.utc)
    return f.isoformat()


def _sugerencia(asunto: str, destinatarios: list[str], textos: list[str]) -> dict:
    """Ayuda tentativa para quien revisa (puede venir vacía o equivocada): cliente por el asunto o el
    destinatario externo; honorario por una expresión frecuente. servicio y ruc quedan al humano.

    Reglas de calidad:
    - cliente: del asunto («Propuesta … - CLIENTE») o del dominio del destinatario externo, saltando los
      correos gratuitos (gmail, hotmail, outlook…) que no identifican a la empresa. Mejor vacío que un
      dominio genérico; el humano lo completa desde la firma o el cuerpo.
    - honorario: solo si hay un monto real (exige al menos un dígito). «USD» sin cifra se descarta.
    - servicio y ruc: siempre vacíos; los decide quien revisa (idealmente contra el catálogo del CRM)."""
    cliente = ""
    m = re.split(r"\s[–-]\s", asunto)          # «Propuesta … - CLIENTE»
    if len(m) > 1 and m[-1].strip():
        cliente = m[-1].strip()
    if not cliente:
        externo = next((d for d in destinatarios
                        if _dominio(d) and _dominio(d) != CENSUS
                        and _dominio(d) not in DOMINIOS_GRATUITOS), "")
        cliente = _dominio(externo).split(".")[0].upper() if externo else ""
    honorario = ""
    patron = re.compile(
        r"(USD\s*\$?\s*(?=[\d.,]*\d)[\d.,]+\s*(?:\+\s*IVA|m[aá]s\s+IVA)?(?:\s*(?:mensual|\+ IVA))?)", re.I)
    for t in textos:
        g = patron.search(t or "")
        if g:
            honorario = re.sub(r"\s+", " ", g.group(1)).strip()
            break
    return {"cliente": cliente, "ruc": "", "servicio": "", "honorario": honorario}


def armar_hilo(hilo: dict, con_adjuntos=None) -> dict:
    """Convierte un hilo de gmail.leer_hilo en el cuerpo del contrato v4 (secciones 3 y 4).
    Por adjunto va solo el TEXTO; el archivo original se sube aparte (ver subir_adjunto).
    `con_adjuntos(id_mensaje, id_adjunto) -> {texto, recortado, tipo}` (inyectable para pruebas)."""
    mensajes_src = hilo.get("mensajes") or []
    if not mensajes_src:
        raise BandejaError("hilo sin mensajes")
    mensajes_src = sorted(mensajes_src, key=lambda m: _iso(m.get("fecha")) or "")
    primero = mensajes_src[0]
    enviada_por = _una_direccion(primero.get("de"))
    dominio_inicial = _dominio(enviada_por) or CENSUS

    mensajes, textos = [], []
    for m in mensajes_src:
        cuerpo = m.get("cuerpo") or ""
        textos.append(cuerpo)
        adjuntos = []
        for a in m.get("adjuntos") or []:
            item = {"nombre": a.get("nombre"), "tipo": a.get("tipo"), "texto": "", "recortado": False}
            if con_adjuntos and a.get("id_adjunto"):
                try:
                    r = con_adjuntos(a["id_mensaje"], a["id_adjunto"])
                    item["texto"], item["recortado"] = r.get("texto", ""), bool(r.get("recortado"))
                    item["tipo"] = r.get("tipo") or item["tipo"]
                    textos.append(item["texto"])
                except gmail.GmailError:
                    pass                      # no se pudo leer el texto: igual va el nombre (y el archivo aparte)
            adjuntos.append(item)
        mensajes.append({
            "id": m.get("id"), "fecha": _iso(m.get("fecha")),
            "de": _una_direccion(m.get("de")), "para": _direcciones(m.get("para")),
            "cc": _direcciones(m.get("cc")),
            "cuerpo": cuerpo.replace("\n[… recortado]", ""),
            "cuerpo_recortado": cuerpo.endswith("[… recortado]"), "adjuntos": adjuntos})

    respondida = any(_dominio(m["de"]) and _dominio(m["de"]) != dominio_inicial for m in mensajes[1:])
    destinatarios = mensajes[0]["para"] + mensajes[0]["cc"]
    return {
        "id_hilo": hilo.get("id_hilo"),
        "asunto": primero.get("asunto") or "",
        "enviada_por": enviada_por,
        "fecha_envio": (_iso(primero.get("fecha"))[:10]),
        "respondida": respondida,
        "sugerencia": _sugerencia(primero.get("asunto") or "", destinatarios, textos),
        "mensajes": mensajes,
    }


def _texto_de_adjunto(id_mensaje: str, id_adjunto: str, svc) -> dict:
    """Lee el adjunto y devuelve solo su texto (para buscar en el CRM). El archivo se sube aparte."""
    nombre, tipo, datos = gmail.descargar_adjunto(id_mensaje, id_adjunto, svc)
    try:
        texto, _ = gmail.texto_de_archivo(nombre, datos)
    except gmail.GmailError:
        texto = ""
    recortado = len(texto) > gmail.MAX_TEXTO_ADJUNTO
    return {"tipo": tipo, "texto": texto[:gmail.MAX_TEXTO_ADJUNTO] + ("\n[… recortado]" if recortado else ""),
            "recortado": recortado}


# ----------------------------------------------------------------- envío del hilo
def _url() -> str:
    return os.environ.get("REV_CORREO_URL") or URL_POR_DEFECTO


def _url_adjuntos() -> str:
    return os.environ.get("REV_CORREO_ADJ_URL") or (_url().rstrip("/") + "/adjuntos")


def _clave() -> str:
    clave = os.environ.get("REV_CORREO_COM", "").strip()
    if not clave:
        raise BandejaError("Falta la variable de entorno REV_CORREO_COM (clave del endpoint del CRM).")
    return clave


def enviar_cuerpo(cuerpo: dict, sesion=None) -> dict:
    """Envía un hilo ya armado al CRM (JSON). Devuelve {'estado','http','id'?,'mensajes_nuevos'?} o lanza."""
    import json
    import requests
    datos = json.dumps(cuerpo, ensure_ascii=False).encode("utf-8")
    if len(datos) > MAX_ENVIO:
        raise BandejaError(f"El hilo {cuerpo.get('id_hilo')} pesa más de 5 MB; recórtelo antes de enviar.")
    cli = sesion or requests
    r = cli.post(_url(), data=datos, headers={"Content-Type": "application/json", "X-Api-Key": _clave()},
                 timeout=30)
    if r.status_code == 401:
        raise BandejaError("401: la clave del endpoint (REV_CORREO_COM) falta o no coincide.")
    if r.status_code == 503:
        raise BandejaError("503: el CRM todavía no tiene configurada la clave; avisar a Census.")
    try:
        cuerpo_r = r.json()
    except ValueError:
        cuerpo_r = {}
    if r.status_code == 422:
        raise BandejaError(f"422: el CRM rechazó el formato: {cuerpo_r.get('detail')}")
    if r.status_code >= 500 or r.status_code == 413:
        raise BandejaError(f"{r.status_code}: fallo temporal del CRM; se reintenta en la próxima corrida.")
    r.raise_for_status()
    return {"estado": cuerpo_r.get("estado", "ok"), "http": r.status_code,
            "id": cuerpo_r.get("id"), "mensajes_nuevos": cuerpo_r.get("mensajes_nuevos")}


# ----------------------------------------------------------------- subida del archivo (v4, multipart)
def _ext(nombre: str) -> str:
    return os.path.splitext(nombre or "")[1].lower()


def subir_adjunto(id_hilo: str, id_mensaje: str, nombre: str, datos: bytes, sesion=None) -> dict:
    """Sube el archivo original de un adjunto (multipart) al endpoint de adjuntos (contrato v4, sección 7).
    Devuelve {'estado','http'}: guardado/reemplazado/sin_cambios, u 'omitido' si no se puede subir
    (pesa de más, tipo no aceptado o macros) — en ese caso queda solo el texto. Lanza en 401/5xx."""
    import requests
    ext = _ext(nombre)
    if len(datos) > MAX_ARCHIVO:
        return {"estado": "omitido", "http": 0, "motivo": "pesa más de 20 MB"}
    if ext in EXT_RECHAZADAS:
        return {"estado": "omitido", "http": 0, "motivo": "archivo con macros"}
    if ext and ext not in EXT_ACEPTADAS:
        return {"estado": "omitido", "http": 0, "motivo": f"tipo no aceptado ({ext})"}
    cli = sesion or requests
    r = cli.post(
        _url_adjuntos(),
        data={"id_hilo": id_hilo, "id_mensaje": id_mensaje, "nombre": nombre},
        files={"archivo": (nombre, datos)},
        headers={"X-Api-Key": _clave()}, timeout=60)
    if r.status_code == 401:
        raise BandejaError("401: la clave del endpoint de adjuntos (REV_CORREO_COM) falta o no coincide.")
    if r.status_code == 404:
        raise BandejaError("404: el hilo/mensaje aún no está en el CRM; se envía primero el hilo.")
    try:
        cuerpo_r = r.json()
    except ValueError:
        cuerpo_r = {}
    if r.status_code in (413, 415):
        return {"estado": "omitido", "http": r.status_code,
                "motivo": "pesa de más" if r.status_code == 413 else "tipo no aceptado"}
    if r.status_code == 422:
        raise BandejaError(f"422: el CRM rechazó el adjunto: {cuerpo_r.get('detail')}")
    if r.status_code >= 500:
        raise BandejaError(f"{r.status_code}: fallo temporal del CRM al subir el adjunto; se reintenta.")
    r.raise_for_status()
    return {"estado": cuerpo_r.get("estado", "guardado"), "http": r.status_code}


# ----------------------------------------------------------------- orquestación
def enviar_propuestas(dias: int = 14, maximo: int = 50, svc=None, sesion=None,
                      consulta: str | None = None) -> dict:
    """Lee los hilos de propuestas del periodo, envía cada hilo (JSON) y luego sube los archivos de sus
    adjuntos (v4). No se detiene por el fallo de un hilo (lo registra y sigue), salvo clave inválida."""
    svc = svc or gmail.servicio()
    q = consulta or f"subject:(propuesta OR propuestas) newer_than:{max(1, int(dias))}d -in:sent"
    hilos = gmail.buscar(q, maximo, svc)
    leer_texto = lambda idm, ida: _texto_de_adjunto(idm, ida, svc)
    resumen = {"revisados": len(hilos), "creadas": 0, "actualizadas": 0, "sin_cambios": 0,
               "adjuntos_subidos": 0, "adjuntos_omitidos": 0, "errores": []}
    for h in hilos:
        try:
            crudo = gmail.leer_hilo(h["id_hilo"], svc)
            cuerpo = armar_hilo(crudo, leer_texto)
            r = enviar_cuerpo(cuerpo, sesion)
            estado = r["estado"]
            resumen["creadas" if estado == "creada" else
                    "actualizadas" if estado == "actualizada" else "sin_cambios"] += 1
            # Subir los archivos originales, después del hilo (sección 7).
            for m in crudo.get("mensajes") or []:
                for a in m.get("adjuntos") or []:
                    if not a.get("id_adjunto"):
                        continue
                    try:
                        nombre, _tipo, datos = gmail.descargar_adjunto(a["id_mensaje"], a["id_adjunto"], svc)
                        ra = subir_adjunto(cuerpo["id_hilo"], m.get("id"), nombre or a.get("nombre"),
                                           datos, sesion)
                        if ra["estado"] in ("guardado", "reemplazado", "sin_cambios"):
                            resumen["adjuntos_subidos"] += 1
                        else:
                            resumen["adjuntos_omitidos"] += 1
                    except gmail.GmailError:
                        resumen["adjuntos_omitidos"] += 1
                    except BandejaError as e:
                        if e.args and str(e.args[0]).startswith("401"):
                            raise
                        resumen["adjuntos_omitidos"] += 1
        except BandejaError as e:
            if e.args and str(e.args[0]).startswith(("401", "503")):
                raise
            resumen["errores"].append({"id_hilo": h["id_hilo"], "asunto": h.get("asunto"), "error": str(e)})
    return resumen
