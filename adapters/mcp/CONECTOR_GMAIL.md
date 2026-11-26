# Conector de Gmail (solo lectura) para leer otro buzón

Sirve para que el agente lea un buzón **distinto** del Gmail conectado en Claude, por ejemplo el correo
donde copian las propuestas de otras áreas. Corre en el mismo servidor que el conector de Supercías.

```
Claude ──HTTPS──> https://<dirección>/mcp/<TOKEN_GMAIL> ──> su servidor ──(API de Gmail, solo lectura)──> buzón
```

- Permiso único: `gmail.readonly`. No puede enviar, borrar, mover ni marcar correos.
- El acceso al buzón (token OAuth) y el token del conector quedan **solo en el servidor**.
- Herramientas: `gmail_cuenta`, `gmail_buscar`, `gmail_leer_hilo`, `gmail_propuestas_en_copia`.
- El dueño del buzón (o el administrador de Google Workspace) debe autorizarlo.

## 1. Crear el acceso en Google Cloud (una vez, 10 minutos)
1. En console.cloud.google.com, cree un proyecto (p. ej. `agente-comercial-census`) con una cuenta de
   censusconsultores.com.ec.
2. **APIs y servicios → Biblioteca → Gmail API → Habilitar.**
3. **Pantalla de consentimiento de OAuth**: tipo **Interno** (solo cuentas de Census; no requiere revisión
   de Google). Nombre de la app: `Agente Comercial Census`.
   Si el buzón a leer NO es de censusconsultores.com.ec, use tipo **Externo**, déjelo en modo prueba y
   agregue ese correo como usuario de prueba (en modo prueba Google pide volver a autorizar cada 7 días).
4. **Credenciales → Crear credenciales → ID de cliente de OAuth → App de escritorio.** Descargue el JSON
   (`client_secret_….json`). Guárdelo fuera del repositorio.

## 2. Autorizar el buzón (una vez, en un computador con navegador)
```bash
pip install -r requirements.txt -r adapters/mcp/requirements-gmail.txt
python adapters/mcp/gmail_autorizar.py --cliente C:\ruta\client_secret.json --salida privado/gmail_token.json
```
Se abre el navegador: inicie sesión **con la cuenta que se quiere leer** y acepte «Ver tus mensajes de
correo electrónico». Debe mostrar: `Listo: token de <correo> guardado en privado/gmail_token.json`.

El archivo `gmail_token.json` es una credencial: cópielo al servidor (p. ej. `/etc/census/gmail_token.json`,
permisos 600) por un canal privado y bórrelo del computador. Nunca al repositorio, al chat ni al correo.

## 3A. Sin servidor: conector local en la app de escritorio de Claude (recomendado para empezar)
No requiere servidor ni aprobación del Owner. Funciona mientras la app de escritorio esté abierta en ese PC
(y en tareas vinculadas a ese computador).
1. Deje el token en `Documentos\census-credenciales\gmail_token.json` (donde lo creó el paso 2).
2. Doble clic en `adapters\mcp\instalar_gmail.bat`: instala dependencias, comprueba el buzón y registra
   `gmail-census` en Claude.
3. Cierre Claude por completo (bandeja → Salir) y ábralo. En Ajustes → Desarrollador debe aparecer `gmail-census`.
4. Pruebe: «¿Qué propuestas nuevas me copiaron en los últimos 30 días?»

## 3B. Con servidor (para usarlo desde la web, el móvil o tareas en la nube)
```bash
pip install -r adapters/mcp/requirements.txt -r adapters/mcp/requirements-gmail.txt
python adapters/mcp/servidor_remoto.py --nuevo-token          # TOKEN_GMAIL (distinto del de Supercías)
export GMAIL_CONECTOR_TOKEN='<TOKEN_GMAIL>'
export GMAIL_TOKEN_FILE=/etc/census/gmail_token.json
python adapters/mcp/gmail_remoto.py                           # escucha en 127.0.0.1:8001
```
Al arrancar muestra qué buzón lee: `Conector Gmail (solo lectura) de <correo> en http://127.0.0.1:8001/mcp/***`.

## 4. Dirección HTTPS y registro en Claude
Igual que el de Supercías (`CONECTOR_REMOTO.md`, pasos 3 y 4), pero con el puerto 8001:
- Prueba: `cloudflared tunnel --url http://localhost:8001`
- Permanente: túnel con nombre o Caddy/nginx con un subdominio propio (p. ej. `gmail-mcp.census.ec`) y
  `GMAIL_DOMINIO=gmail-mcp.census.ec`.

Claude → Ajustes → Conectores → Añadir conector personalizado:
- Nombre: `Gmail Census (lectura)`
- URL: `https://<dirección>/mcp/<TOKEN_GMAIL>`

## 5. Usar
En un chat del Proyecto, con el conector activo:
- «¿Qué propuestas de otras áreas me copiaron en los últimos 30 días?»
- «Resume la propuesta de Paola Mora a Ecom: cliente, servicio, honorario y si respondieron.»

## Seguridad
- **La URL del conector da acceso a ese buzón.** No la comparta con el grupo: regístrela solo en la cuenta
  de Claude de quien deba leer ese correo. Si se filtra: `--nuevo-token`, reinicie y actualice la URL.
- Para cortar el acceso al buzón: myaccount.google.com/permissions (cuenta del buzón) → quitar
  «Agente Comercial Census», y borre el `gmail_token.json` del servidor.
- Rutas distintas de `/mcp/<TOKEN_GMAIL>` responden 404; el token no aparece en el registro.

## Dejarlo corriendo (systemd)
`/etc/systemd/system/gmail-census.service`:
```ini
[Unit]
Description=Conector Gmail Census (solo lectura)
After=network-online.target

[Service]
WorkingDirectory=/opt/mi-agente-analisis
EnvironmentFile=/etc/gmail-census.env
ExecStart=/opt/mi-agente-analisis/.venv/bin/python adapters/mcp/gmail_remoto.py
Restart=always
User=supercias

[Install]
WantedBy=multi-user.target
```
`/etc/gmail-census.env` (permisos 600): `GMAIL_CONECTOR_TOKEN=...` y `GMAIL_TOKEN_FILE=/etc/census/gmail_token.json`.
Luego: `sudo systemctl enable --now gmail-census`.
