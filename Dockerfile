# Imagen del CONECTOR DE GMAIL (solo lectura) para Google Cloud Run.
# Guía: adapters/mcp/CONECTOR_GMAIL.md (sección "Siempre encendido en Google Cloud Run").
# Secretos (Secret Manager, nunca en la imagen): GMAIL_TOKEN_JSON y GMAIL_CONECTOR_TOKEN.
FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir "mcp>=1.2,<2" "uvicorn>=0.30" "PyYAML>=6.0" \
    "google-api-python-client>=2.100" "google-auth>=2.20" "google-auth-oauthlib>=1.0" \
    "python-pptx>=1.0" "python-docx>=1.1" "openpyxl>=3.1" "pymupdf>=1.24"
COPY core/__init__.py core/conocimiento.py core/gmail.py core/
COPY adapters/mcp/servidor_remoto.py adapters/mcp/gmail_server.py adapters/mcp/gmail_remoto.py adapters/mcp/
ENV HOST=0.0.0.0 PORT=8080 PYTHONUNBUFFERED=1
CMD ["python", "adapters/mcp/gmail_remoto.py"]
