"""Envía las propuestas del correo a la bandeja del CRM (census-tracking-web).

Lee los hilos de Gmail con «propuesta» en el asunto (core.gmail, solo lectura), arma el cuerpo del
contrato v3 — «Contrato de API — Bandeja de propuestas desde el correo» — y lo envía al endpoint del CRM.
El CRM deja cada hilo en una bandeja para que el equipo comercial decida; aquí NO se crea nada en el CRM.

El envío es idempotente: se puede correr cada cierto tiempo y el CRM no duplica (identifica el hilo por
`id_hilo` y cada mensaje por su `id` de Gmail). Pensado para una tarea programada en el servidor.

Variables de entorno:
  REV_CORREO_COM   (obligatoria) la clave del endpoint (cabecera X-Api-Key). Nunca en el código.
  REV_CORREO_URL   (opcional) URL del endpoint; por defecto la del contrato.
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
MAX_ENVIO = 5 * 1024 * 1024        # 5 MB por envío (el CRM responde 413 si se pasa)
CENSUS = "censusconsultores.com.ec"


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
    destinatario externo; honorario por una expresión frecuente. servicio y ruc quedan al humano."""
    cliente = ""
    m = re.split(r"\s[–-]\s", asunto)          # «Propuesta … - CLIENTE»
    if len(m) > 1 and m[-1].strip():
        cliente = m[-1].strip()
    if not cliente:
        externo = next((d for d in destinatarios if _dominio(d) and _dominio(d) != CENSUS), "")
        cliente = _dominio(externo).split(".")[0].upper() if externo else ""
    honorario = ""
    patron = re.compile(r"(USD\s*\$?\s*[\d.,]+\s*(?:\+\s*IVA|m[aá]s\s+IVA)?(?:\s*(?:mensual|\+ IVA))?)", re.I)
    for t in textos:
        g = patron.search(t or "")
        if g:
            honorario = re.sub(r"\s+", " ", g.group(1)).strip()
            break
    return {"cliente": cliente, "ruc": "", "servicio": "", "honorario": honorario}


def armar_hilo(hilo: dict, con_adjuntos=None) -> dict:
    """Convierte un hilo de gmail.leer_hilo en el cuerpo del contrato v3.
    `con_adjuntos(id_mensaje, id_adjunto) -> {texto, recortado}` lee cada adjunto (inyectable para pruebas)."""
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
            item = {"nombre": a.get("nombre"), "tipo": a.get("tipo"), "texto": "", "recortado": False,
                    "contenido_base64": "", "tamano": a.get("tamano"), "adjunto_incluido": False}
            if con_adjuntos and a.get("id_adjunto"):
                try:
                    r = con_adjuntos(a["id_mensaje"], a["id_adjunto"])
                    item["texto"], item["recortado"] = r.get("texto", ""), bool(r.get("recortado"))
                    item["contenido_base64"] = r.get("base64", "")
                    item["tipo"] = r.get("tipo") or item["tipo"]
                    item["tamano"] = r.get("tamano", item["tamano"])
                    item["adjunto_incluido"] = bool(item["contenido_base64"])
                    textos.append(item["texto"])
                except gmail.GmailError:
                    pass                      # no se pudo bajar/leer: queda sin texto ni archivo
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


def _adjunto_con_binario(id_mensaje: str, id_adjunto: str, svc) -> dict:
    """Baja el adjunto: texto (para buscar) + archivo original en base64 (para abrirlo en el CRM)."""
    import base64 as b64
    nombre, tipo, datos = gmail.descargar_adjunto(id_mensaje, id_adjunto, svc)
    try:
        texto, _ = gmail.texto_de_archivo(nombre, datos)
    except gmail.GmailError:
        texto = ""                            # imagen, escaneado o formato sin texto: igual va el archivo
    recortado = len(texto) > gmail.MAX_TEXTO_ADJUNTO
    return {"tipo": tipo, "tamano": len(datos), "base64": b64.b64encode(datos).decode(),
            "texto": texto[:gmail.MAX_TEXTO_ADJUNTO] + ("\n[… recortado]" if recortado else ""),
            "recortado": recortado}


def _ajustar_tamano(cuerpo: dict, limite: int = MAX_ENVIO - 512 * 1024) -> dict:
    """Si el envío supera el límite, quita el archivo original (base64) de los adjuntos más pesados —
    conservando su texto— hasta que quepa. Marca `adjunto_incluido=false` en los que se omiten."""
    import json
    adjuntos = [a for m in cuerpo["mensajes"] for a in m["adjuntos"] if a.get("contenido_base64")]
    adjuntos.sort(key=lambda a: len(a["contenido_base64"]), reverse=True)
    for a in adjuntos:
        if len(json.dumps(cuerpo, ensure_ascii=False).encode("utf-8")) <= limite:
            break
        a["contenido_base64"], a["adjunto_incluido"] = "", False
    return cuerpo


# ----------------------------------------------------------------- envío
def _url() -> str:
    return os.environ.get("REV_CORREO_URL") or URL_POR_DEFECTO


def _clave() -> str:
    clave = os.environ.get("REV_CORREO_COM", "").strip()
    if not clave:
        raise BandejaError("Falta la variable de entorno REV_CORREO_COM (clave del endpoint del CRM).")
    return clave


def enviar_cuerpo(cuerpo: dict, sesion=None) -> dict:
    """Envía un cuerpo ya armado al CRM. Devuelve {'estado', 'http', 'id'?, 'mensajes_nuevos'?} o lanza."""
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


def enviar_propuestas(dias: int = 14, maximo: int = 50, svc=None, sesion=None,
                      consulta: str | None = None) -> dict:
    """Lee los hilos de propuestas del periodo y los envía a la bandeja del CRM. No se detiene por el
    fallo de un hilo (lo registra y sigue), salvo que la clave sea inválida."""
    svc = svc or gmail.servicio()
    q = consulta or f"subject:(propuesta OR propuestas) newer_than:{max(1, int(dias))}d -in:sent"
    hilos = gmail.buscar(q, maximo, svc)
    leer = lambda idm, ida: _adjunto_con_binario(idm, ida, svc)
    resumen = {"revisados": len(hilos), "creadas": 0, "actualizadas": 0, "sin_cambios": 0, "errores": []}
    for h in hilos:
        try:
            cuerpo = _ajustar_tamano(armar_hilo(gmail.leer_hilo(h["id_hilo"], svc), leer))
            r = enviar_cuerpo(cuerpo, sesion)
            estado = r["estado"]
            resumen["creadas" if estado == "creada" else
                    "actualizadas" if estado == "actualizada" else "sin_cambios"] += 1
        except BandejaError as e:
            if e.args and str(e.args[0]).startswith(("401", "503")):
                raise
            resumen["errores"].append({"id_hilo": h["id_hilo"], "asunto": h.get("asunto"), "error": str(e)})
    return resumen
