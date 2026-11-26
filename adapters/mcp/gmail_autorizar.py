"""Autoriza UNA VEZ la lectura de un buzón de Gmail y guarda el token (permiso gmail.readonly).

Requisitos: el archivo client_secret.json de un cliente OAuth "App de escritorio" del proyecto de Google
Cloud de Census (pasos en CONECTOR_GMAIL.md). Ejecutar en un computador con navegador:

    python adapters/mcp/gmail_autorizar.py --cliente ruta/client_secret.json --salida privado/gmail_token.json

Se abre el navegador: iniciar sesión con la cuenta de Gmail que se quiere leer y aceptar "Ver tus mensajes
de correo electrónico". El token resultante es una credencial: copiarlo al servidor con permisos 600 y no
subirlo nunca al repositorio, al chat ni al correo.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ALCANCE = ["https://www.googleapis.com/auth/gmail.readonly"]


def main() -> int:
    a = argparse.ArgumentParser(description="Autoriza la lectura de un buzón de Gmail (solo lectura)")
    a.add_argument("--cliente", required=True, help="client_secret.json del cliente OAuth (App de escritorio)")
    a.add_argument("--salida", default="privado/gmail_token.json", help="dónde guardar el token")
    args = a.parse_args()
    from google_auth_oauthlib.flow import InstalledAppFlow
    flujo = InstalledAppFlow.from_client_secrets_file(args.cliente, ALCANCE)
    cred = flujo.run_local_server(port=0, prompt="consent", access_type="offline",
                                  authorization_prompt_message="Abra esta dirección e inicie sesión con la cuenta a leer: {url}")
    if not cred.refresh_token:
        raise SystemExit("Google no entregó refresh token. Quite el acceso en myaccount.google.com/permissions y repita.")
    salida = Path(args.salida)
    salida.parent.mkdir(parents=True, exist_ok=True)
    salida.write_text(cred.to_json(), encoding="utf-8")
    try:
        os.chmod(salida, 0o600)
    except OSError:
        pass
    from googleapiclient.discovery import build
    correo = build("gmail", "v1", credentials=cred, cache_discovery=False).users().getProfile(userId="me").execute()
    print(f"Listo: token de {correo.get('emailAddress')} guardado en {salida} (solo lectura).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
