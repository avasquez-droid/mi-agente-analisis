"""Conector REMOTO de Gmail (solo lectura) para Claude: servidor MCP por HTTPS, igual que el de Supercías.

Variables de entorno:
  GMAIL_CONECTOR_TOKEN  (obligatoria) secreto de 32+ caracteres, DISTINTO del de Supercías.
                        Generar: python adapters/mcp/servidor_remoto.py --nuevo-token
  GMAIL_TOKEN_FILE      (obligatoria en el servidor) token OAuth del buzón, creado con gmail_autorizar.py
  GMAIL_DOMINIO         (opcional) dominio público, p. ej. gmail-mcp.census.ec (restringe la cabecera Host)
  HOST, PORT            (opcional) por defecto 127.0.0.1 y 8001

Arranque: python adapters/mcp/gmail_remoto.py      Guía: adapters/mcp/CONECTOR_GMAIL.md
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(RAIZ), str(RAIZ / "adapters" / "mcp")]

log = logging.getLogger("supercias-remoto")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    from servidor_remoto import _registrar_accesos, crear_app
    from gmail_server import servidor
    from core import gmail
    token = os.environ.get("GMAIL_CONECTOR_TOKEN", "").strip()
    if not token:
        raise SystemExit("Falta GMAIL_CONECTOR_TOKEN. Genere uno con: python adapters/mcp/servidor_remoto.py --nuevo-token")
    if token == os.environ.get("SUPERCIAS_TOKEN", "").strip():
        raise SystemExit("GMAIL_CONECTOR_TOKEN debe ser distinto del token de Supercías.")
    cuenta = gmail.cuenta()                     # falla aquí si el token del buzón no sirve
    app = _registrar_accesos(crear_app(token, os.environ.get("GMAIL_DOMINIO") or None, servidor), token)
    host, puerto = os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", "8001"))
    log.info("Conector Gmail (solo lectura) de %s en http://%s:%s/mcp/***", cuenta, host, puerto)
    import uvicorn
    uvicorn.run(app, host=host, port=puerto, access_log=False, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
