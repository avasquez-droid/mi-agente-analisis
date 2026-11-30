# Conector de Gmail (solo lectura) para leer otro buzón

Sirve para que el agente lea un buzón **distinto** del Gmail conectado en Claude, por ejemplo el correo
donde copian las propuestas de otras áreas. Corre en el mismo servidor que el conector de Supercías.

```
Claude ──HTTPS──> https://<dirección>/mcp/<TOKEN_GMAIL> ──> su servidor ──(API de Gmail, solo lectura)──> buzón
```

- Permiso único: `gmail.readonly`. No puede enviar, borrar, mover ni marcar correos.
- El acceso al buzón (token OAuth) y el token del conector quedan **solo en el servidor**.
- Herramientas: `gmail_cuenta`, `gmail_buscar`, `gmail_leer_hilo`, `gmail_leer_adjunto` (texto de PDF, PPTX, DOCX, XLSX), `gmail_propuestas_en_copia`.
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

## 3C. Siempre encendido en Google Cloud Run (sin servidor propio ni PC encendido)
Corre en el mismo proyecto de Google Cloud (`agente-comercial-census`). Todo se hace desde el navegador,
en **Cloud Shell** (icono `>_` arriba a la derecha de console.cloud.google.com). Requiere tener una cuenta
de facturación vinculada al proyecto; con este uso queda dentro del nivel gratuito de Cloud Run.

1. En Cloud Shell, menú ⋮ → **Subir** → `gmail_token.json`. Luego:
   ```bash
   gcloud config set project agente-comercial-census
   gcloud services enable run.googleapis.com cloudbuild.googleapis.com secretmanager.googleapis.com artifactregistry.googleapis.com
   gcloud secrets create gmail-token --data-file=gmail_token.json && rm gmail_token.json
   python3 -c "import secrets; print(secrets.token_urlsafe(32), end='')" | gcloud secrets create gmail-conector-token --data-file=-
   N=$(gcloud projects describe agente-comercial-census --format='value(projectNumber)')
   for s in gmail-token gmail-conector-token; do gcloud secrets add-iam-policy-binding $s \
     --member="serviceAccount:$N-compute@developer.gserviceaccount.com" --role=roles/secretmanager.secretAccessor; done
   git clone https://github.com/avasquez-droid/mi-agente-analisis.git && cd mi-agente-analisis
   gcloud run deploy gmail-census --source . --region us-east1 --allow-unauthenticated \
     --set-secrets GMAIL_TOKEN_JSON=gmail-token:latest,GMAIL_CONECTOR_TOKEN=gmail-conector-token:latest \
     --min-instances 0 --max-instances 1 --memory 512Mi
   ```
2. Al terminar muestra `Service URL: https://gmail-census-….run.app`. Pruebe `<Service URL>/salud` → `ok`.
3. Token del conector (para armar la URL; no lo comparta):
   `gcloud secrets versions access latest --secret=gmail-conector-token`
4. En Claude, conector personalizado con URL `<Service URL>/mcp/<token del paso 3>`. La dirección es fija.

Actualizar tras cambios en el repositorio: en Cloud Shell, `cd mi-agente-analisis && git pull` y repetir el
`gcloud run deploy …`. Si se vuelve a autorizar el buzón: `gcloud secrets versions add gmail-token --data-file=gmail_token.json`.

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

## Envío automático a la bandeja del CRM (census-tracking-web)
El comando `bandeja` lee las propuestas del correo y las envía al endpoint del CRM (contrato v4). No crea
nada en el CRM: deja cada hilo en una bandeja para que el equipo comercial decida. Es idempotente, así que
se puede correr cada cierto tiempo sin duplicar. Corre en el servidor; no necesita que Claude esté abierto.

Variables (en el `.env` del proceso, nunca en el código):
```bash
export REV_CORREO_COM='<clave del endpoint>'          # la misma de REV_CORREO_COM en el CRM
export REV_CORREO_URL='https://app.censusconsultores.com.ec/api/comercial/propuestas-correo'  # opcional
export GMAIL_TOKEN_FILE=/etc/census/gmail_token.json   # o GMAIL_TOKEN_JSON
```
Prueba manual (un solo hilo reciente): `python -m core.cli bandeja --dias 1`
Imprime cuántos hilos se crearon, actualizaron o quedaron sin cambios, y los que fallaron.

Tarea programada (systemd timer) — `/etc/systemd/system/bandeja-correo.service`:
```ini
[Unit]
Description=Enviar propuestas del correo a la bandeja del CRM
After=network-online.target
[Service]
Type=oneshot
WorkingDirectory=/opt/mi-agente-analisis
EnvironmentFile=/etc/census/bandeja.env
ExecStart=/opt/mi-agente-analisis/.venv/bin/python -m core.cli bandeja --dias 14
```
`/etc/systemd/system/bandeja-correo.timer`:
```ini
[Unit]
Description=Bandeja de propuestas cada hora
[Timer]
OnCalendar=hourly
Persistent=true
[Install]
WantedBy=timers.target
```
`/etc/census/bandeja.env` (permisos 600) con `REV_CORREO_COM=…`, `REV_CORREO_URL=…` y `GMAIL_TOKEN_FILE=…`.
Activar: `sudo systemctl enable --now bandeja-correo.timer`. Ver la última corrida: `journalctl -u bandeja-correo`.

### Archivo original de los adjuntos (contrato v4, sección 7)
El hilo se envía igual (texto de cada adjunto en el JSON). Además, **después de enviar el hilo**, el proceso
sube el **archivo original** de cada adjunto, uno por uno, en una llamada aparte (multipart) a:

```
POST https://app.censusconsultores.com.ec/api/comercial/propuestas-correo/adjuntos
Cabecera: X-Api-Key: <la misma clave del hilo>
Campos:   id_hilo, id_mensaje, nombre, archivo (el archivo tal cual vino en el correo)
```

Así el equipo abre o descarga el documento desde el CRM, no solo su texto. Es idempotente: subir el mismo
archivo otra vez no lo duplica. Límite 20 MB por archivo; tipos aceptados: PDF, Word (.docx/.doc),
Excel (.xlsx/.xls), PowerPoint (.pptx/.ppt), imágenes PNG/JPG, CSV y texto. Los archivos con macros
(.xlsm, .docm…) se descartan: queda solo el texto. Si un archivo pesa de más o el CRM lo rechaza
(413/415), el proceso lo omite y el hilo igual queda con su texto.

La URL del endpoint de adjuntos se deriva de `REV_CORREO_URL` (la del hilo + `/adjuntos`); para apuntarla a
otra dirección, `export REV_CORREO_ADJ_URL='…'`. La corrida imprime también `adjuntos subidos` y
`adjuntos omitidos`.
