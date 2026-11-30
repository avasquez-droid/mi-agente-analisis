"""Pruebas del Agente Comercial (usan solo datos ficticios)."""
from datetime import date
from pathlib import Path
import subprocess
import sys

import docx
import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from core import conocimiento as kb  # noqa: E402
from core.contratos import armar_contrato, generar_contrato, letras, ordinal, usd  # noqa: E402
from core.informe_reader import a_numero, leer_informe, metricas  # noqa: E402
from core.oportunidades import analizar_grupo, evaluar_expresion, honorario_potencial  # noqa: E402

INFORME = RAIZ / "examples" / "informe_ejemplo.docx"
CLIENTE = {"razon_social": "EMPRESA DEMO S.A.", "ruc": "0990000000001", "representante": "Juan Pérez",
           "cargo": "Gerente General", "ciudad": "Guayaquil", "provincia": "Guayas", "correos": ["demo@demo.ec"]}


@pytest.fixture(scope="session")
def informe():
    if not INFORME.exists():
        subprocess.run([sys.executable, str(RAIZ / "examples" / "generar_informe_ejemplo.py")], check=True)
    return leer_informe(INFORME)


def test_numeros():
    assert a_numero("$ 1,226,322.14") == 1226322.14
    assert a_numero("($ 158,282.67)") == -158282.67
    assert a_numero("$ -") == 0.0
    assert a_numero("-") is None
    assert a_numero("799,0000") == 799.0


def test_lectura_informe(informe):
    assert informe.ruc_main == "0990000001001"
    assert informe.anio_ref == 2025
    assert len(informe.empresas) == 2
    m = metricas(informe.main, informe.anio_ref)
    assert m["isd_ref"] == 164000.0
    assert m["reg70_total"] == 310000.0
    assert m["proyeccion_devolucion_ir"] == 18500.0
    assert m["juicios_cobro_actor"] == 1
    assert m["accionistas_pn"] == 1        # identificación de 10 dígitos


def test_discrepancia_detectada(informe):
    assert any("REG 70" in d for d in informe.discrepancias)


def test_oportunidades(informe):
    r = analizar_grupo(informe)
    ids = {(o.ruc, o.servicio_id) for o in r["oportunidades"]}
    assert ("0990000001001", "planificacion_isd") in ids
    assert ("0990000001001", "deposito_aduanero") in ids
    assert ("0990000002001", "devolucion_iva") in ids
    assert ("0990000002001", "defensa_laboral") in ids
    # cobranza extrajudicial y judicial son alternativas: se cuenta solo la mayor
    total = honorario_potencial(r["oportunidades"])
    suma_simple = sum(o.honorario["monto"] or 0 for o in r["oportunidades"] if o.honorario["modelo"] != "mensual")
    assert total < suma_simple


def test_expresiones():
    assert evaluar_expresion("max(a - b, 0)", {"a": 5, "b": 8}) == 0
    with pytest.raises(ValueError):
        evaluar_expresion("__import__('os')", {})


def test_formatos():
    assert usd(450000) == "USD $450.000,00"
    assert letras(450000) == "Cuatrocientos Cincuenta Mil 00/100"
    assert ordinal(13) == "DÉCIMA TERCERA"


@pytest.mark.parametrize("sid", [s for s, d in kb.servicios().items() if d.get("clausulas")])
def test_todos_los_contratos(sid, tmp_path):
    variables = {k: m.get("ejemplo") for k, m in (kb.clausulas_servicio(sid).get("variables") or {}).items()}
    c = generar_contrato(sid, CLIENTE, variables, date(2026, 11, 9), tmp_path)
    assert c.archivo.exists()
    texto = "\n".join(p.text for p in docx.Document(str(c.archivo)).paragraphs)
    assert "PRIMERA: INTERVINIENTES" in texto
    assert "EMPRESA DEMO S.A." in texto
    assert "[COMPLETAR" not in texto, f"{sid}: quedaron marcadores con las variables de ejemplo"


def test_faltantes_se_marcan():
    c = armar_contrato("devolucion_iva", {"razon_social": "X S.A."}, {}, date(2026, 11, 9))
    assert "periodo" in c.pendientes
    assert "cliente.ruc" in " ".join(c.pendientes) or "ruc" in " ".join(c.pendientes)


def test_referencias_internas():
    c = armar_contrato("reclamo_aranceles_omc", CLIENTE, {"importaciones_desde": "enero 2024",
                                                         "importaciones_hasta": "diciembre 2025"})
    plazo = next(x for x in c.clausulas if x.clave == "plazo")
    assert "cláusula TERCERA" in plazo.parrafos[0]


def test_acuerdo_confidencialidad(tmp_path):
    from core.documentos import generar_documento
    cliente = {**CLIENTE, "representada_por": "REPRESENTACIONES DEMO CIA. LTDA.", "cedula": "0000000001"}
    d = generar_documento("acuerdo_confidencialidad", cliente, {"sector": "farmacéutico"}, date(2026, 10, 16), tmp_path)
    texto = d.texto()
    assert "quien a su vez es representada por Juan Pérez" in texto
    assert "farmacéutico" in texto
    assert "cinco (5) años" in texto
    assert "a los 16 días del mes de octubre de 2026" in d.cierre
    assert "CENSUSCONSULTORES”" not in texto        # una sola denominación de Census
    assert d.archivo.exists()


def test_confidencialidad_sin_cedula_queda_pendiente():
    from core.documentos import armar_documento
    d = armar_documento("acuerdo_confidencialidad", CLIENTE, {}, date(2026, 10, 16))
    assert "cédula del representante" in d.pendientes


@pytest.mark.parametrize("sid", [s for s, d in kb.servicios().items() if d.get("propuesta")])
def test_textos_de_propuesta(sid):
    import yaml
    from core.propuestas import armar_propuesta, plantilla_servicio
    variables = {k: m.get("ejemplo") for k, m in (plantilla_servicio(sid).get("variables") or {}).items()}
    p = armar_propuesta(sid, {"razon_social": "EMPRESA DEMO S.A."}, variables, date(2026, 11, 9))
    assert p.portada and p.objetivo and p.alcance and p.honorarios
    assert "[COMPLETAR" not in p.texto(), f"{sid}: {p.pendientes}"


def test_pptx_de_propuesta(tmp_path):
    from core.propuestas import PLANTILLA, generar_propuesta
    if not PLANTILLA.exists():
        pytest.skip("La plantilla de propuestas es privada (privado/plantillas/propuesta_base.pptx)")
    from pptx import Presentation
    p = generar_propuesta("control_posterior_aduanero", {"razon_social": "EMPRESA DEMO S.A."},
                          {"mercancia": "neumáticos", "periodo": "2024", "monto": 100000}, date(2026, 11, 9), tmp_path)
    prs = Presentation(str(p.archivo))
    textos = "\n".join(sh.text_frame.text for s in prs.slides for sh in s.shapes if sh.has_text_frame)
    assert "EMPRESA DEMO S.A." in textos and "[COMPLETAR" not in textos and "<<" not in textos
    tabla = next(sh.table for s in prs.slides for sh in s.shapes if sh.has_table)
    assert len(tabla.rows) == 5          # cabecera + 4 etapas
    # PowerPoint ignora el texto que va después de <a:endParaRPr>: debe ser siempre el último
    ns = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    for s in prs.slides:
        for par in s._element.iter(f"{ns}p"):
            hijos = [c.tag for c in par]
            if f"{ns}endParaRPr" in hijos:
                assert hijos.index(f"{ns}endParaRPr") == len(hijos) - 1


def test_propuesta_adicionales_y_notas_opcionales(tmp_path):
    from core.propuestas import PLANTILLA, armar_propuesta, generar_propuesta
    cliente = {"razon_social": "EMPRESA DEMO S.A."}
    sin = armar_propuesta("planificacion_tributaria", cliente, {"ejercicio": 2026}, date(2026, 11, 9))
    assert {c for c, _ in sin.por_confirmar} == {"implementacion"}
    assert sin.notas[0].startswith("Los honorarios no incluyen gastos notariales") and "planificación tributaria no" not in sin.notas[0]
    con = armar_propuesta("planificacion_tributaria", cliente, {"ejercicio": 2026, "confirmadas": ["gastos"],
                          "antecedentes": ["Contexto dado por el usuario."]}, date(2026, 11, 9), ["planificacion_isd"])
    assert sum("notariales" in n for n in con.notas) == 1 and con.antecedentes == ["Contexto dado por el usuario."]
    assert "El servicio de planificación tributaria no se encuentra incluido" in con.notas[0]   # incluye ISD
    assert len(con.honorarios) == 2 and len(con.alcance) == 2 and " y " in con.referencia
    if not PLANTILLA.exists():
        return
    from pptx import Presentation
    p = generar_propuesta("devolucion_iva", cliente, {"periodo": "diciembre 2026"}, date(2026, 11, 9), tmp_path)
    prs = Presentation(str(p.archivo))
    textos = "\n".join(sh.text_frame.text for s in prs.slides for sh in s.shapes if sh.has_text_frame)
    assert "<<" not in textos and "devolución de retenciones de IVA hasta diciembre 2026." in textos
    razon = next(r for sh in prs.slides[1].shapes if sh.has_text_frame for par in sh.text_frame.paragraphs
                 for r in par.runs if r.text == "EMPRESA DEMO S.A.")
    assert razon.font.bold and str(razon.font.color.rgb) == "BDA02D"
    fuentes = {r.font.name for s in prs.slides for sh in s.shapes if sh.has_text_frame
               for par in sh.text_frame.paragraphs for r in par.runs if r.font.name}
    assert fuentes <= {"Arial"}


def test_fuente_del_documento(tmp_path):
    """Normal debe quedar en la fuente del formato (no Calibri de la plantilla)."""
    from core.documentos import generar_documento
    c = generar_contrato("devolucion_iva", CLIENTE, {"periodo": "diciembre 2026"}, date(2026, 11, 9), tmp_path)
    d = docx.Document(str(c.archivo))
    assert d.styles["Normal"].font.name == "Georgia" and d.styles["Normal"].font.size.pt == 10.5
    assert {r.font.name for p in d.paragraphs for r in p.runs} == {"Georgia"}   # título incluido
    n = generar_documento("acuerdo_confidencialidad", CLIENTE, {}, date(2026, 11, 9), tmp_path)
    assert docx.Document(str(n.archivo)).styles["Normal"].font.name == "Arial"


def test_exclusion_por_servicio_activo():
    from core.oportunidades import evaluar_empresa
    base = {"nombre": "X", "ruc": "1", "ct_iva_ref": 200000.0, "ct_ir_ref": 0.0, "proyeccion_devolucion_ir": 0.0}
    sin = {o.servicio_id for o in evaluar_empresa({**base, "servicios": []})}
    assert "devolucion_iva" in sin
    activo = [{"servicio": "Devoluciones", "estado": "Activo", "fecha": "2026-01-01"}]
    assert "devolucion_iva" not in {o.servicio_id for o in evaluar_empresa({**base, "servicios": activo})}
    gestion = [{"servicio": "Devoluciones", "estado": "En gestión comercial", "fecha": "2026-01-01"}]
    assert "devolucion_iva" not in {o.servicio_id for o in evaluar_empresa({**base, "servicios": gestion})}
    inactivo = [{"servicio": "Devoluciones", "estado": "Inactivo", "fecha": "2024-05-01"}]
    op = next(o for o in evaluar_empresa({**base, "servicios": inactivo}) if o.servicio_id == "devolucion_iva")
    assert any("inactivo desde 2024-05-01" in m for m in op.motivos)


def _base_ficticia(ruta):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Clientes"
    ws.append(["Cliente", "RUC", "ESTADO RUC", "Grupo", "Nombres y Apellidos", "Cargo (administradores actuales)",
               "Nombres y Apellidos (accionistas)", "Cargo (accionistas)", "Referidor", "Ciudad",
               "ACTIVIDAD ECONOMICA PRINCIPAL", "Sector ", "Tipo de Actividad", "CRÉDITO TRIBUTARIO (IVA)\n2025",
               "CRÉDITO TRIBUTARIO (IR)\n2025", "IMP CAUSADO \n2025", "PROYECCION IR\n2025", "ISD 2025", "ISD 2026",
               "DEUDORES COMERCIALES Y OTRAS CUENTAS POR COBRAR NO RELACIONADOS", "GASTO DETERIORO",
               "SUELDOS Y BENEFICIOS SOCIALES", "SUELDOS, SALARIOS Y DEMÁS REMUNERACIONES",
               "ESTIMACION DE SUELDOS Y SALARIOS", "N° \nTrabajadores", "Estado  CENSUS", "Servicio", "Estado",
               "Última fecha", "OPORTUNIDADES", "OBSERVACIÓN COMERCIAL", "FECHA OBSERVACIÓN"])
    ws.append([None] * 32)
    ws.append(["DEMO HOTEL S.A.", "0990000003001", "ACTIVO", "NO", "PEREZ JUAN", "GERENTE GENERAL (RL)",
               "PEREZ JUAN\nINVERSIONES DEMO S.A.", "ACCIONISTA NACIONAL\nACCIONISTA NACIONAL", "", "Guayaquil",
               "ACTIVIDADES DE ALOJAMIENTO", "Hotelero", "Servicios", 250000, 0, 0, 0, 150000, 0, 1500000, 0, 0,
               0, 0, 150, "Activo", "", "", "", "", "", ""])
    s = wb.create_sheet("servicios")
    s.append(["Cliente", "RUC", "Servicio", "Estado", "Última fecha", "Fuentes", "Detalle"])
    s.append(["DEMO HOTEL S.A.", "0990000003001", "Devoluciones", "Activo", "2026-05-01", "Facturación", ""])
    s.append(["DEMO HOTEL S.A.", "0990000003001", "Cobranzas", "Inactivo", "2023-02-01", "Facturación", ""])
    wb.save(ruta)


def test_base_comercial_y_criterios(tmp_path):
    from core.base_clientes import cargar_base
    from core.oportunidades import evaluar_empresa
    ruta = tmp_path / "base.xlsx"
    _base_ficticia(ruta)
    b = cargar_base(ruta)
    c = b.por_ruc("0990000003001")
    assert c["sector"] == "Hotelero" and c["accionistas_pn"] == 1 and len(c["servicios"]) == 2
    ids = {o.servicio_id for o in evaluar_empresa(c)}
    assert "devolucion_iva" not in ids           # Devoluciones activo → excluida
    assert {"cobranza_extrajudicial", "planificacion_isd", "consultoria_laboral",
            "exoneracion_ir", "proteccion_patrimonial"} <= ids
    assert b.buscar("demo hotel")[0]["ruc"] == "0990000003001"


def test_cargo_gerente_siempre_gerente_general():
    from core.contratos import normalizar_cargo
    assert normalizar_cargo("Gerente") == "Gerente General"
    assert normalizar_cargo("GERENTE (RL)") == "Gerente General"
    assert normalizar_cargo("PRESIDENTE (ADM)") == "Presidente"
    assert normalizar_cargo("Gerente General") == "Gerente General"
    c = armar_contrato("devolucion_iva", {**CLIENTE, "cargo": "Gerente"}, {"periodo": "diciembre 2026"}, date(2026, 11, 9))
    assert "por intermedio de su Gerente General," in c.clausulas[0].parrafos[0]


def test_presentacion_cobranza(tmp_path):
    from core.presentacion_cobranzas import PLANTILLA, generar_presentacion
    if not PLANTILLA.exists():
        pytest.skip("La presentación de Census Cobranzas es privada (privado/plantillas/presentacion_cobranzas.pdf)")
    import pymupdf
    ruta = generar_presentacion("EMPRESA DEMO S.A.", "financiera", tmp_path)
    texto = "".join(p.get_text() for p in pymupdf.open(str(ruta))).replace("\xa0", " ")   # la Arial embebida mapea el espacio a NBSP
    assert "EMPRESA DEMO S.A." in texto and "Etatex" not in texto and "cooperativa" not in texto


def test_nota_gastos_obligatoria():
    from core.propuestas import armar_propuesta, nota_gastos
    plan = "El servicio de planificación tributaria no se encuentra incluido"
    cliente = {"razon_social": "EMPRESA DEMO S.A."}
    isd = armar_propuesta("planificacion_isd", cliente, {}, date(2026, 11, 9))
    assert plan in isd.notas[0] and sum("notariales" in n for n in isd.notas) == 1
    iva = armar_propuesta("devolucion_iva", cliente, {"periodo": "diciembre 2026"}, date(2026, 11, 9))
    assert iva.notas[0].startswith("Los honorarios no incluyen") and plan not in iva.notas[0]
    assert not any(c == "gastos" for c, _ in iva.por_confirmar)
    for titulo in ("ESTRUCTURACIÓN DEL NEGOCIO", "Planificación Patrimonial", "ISD diferenciado", "Pago indebido de ISD"):
        assert plan in nota_gastos(["otro"], [titulo])
    assert plan not in nota_gastos(["devolucion_iva"], ["Devolución de IVA"])


# ----------------------------------------------------------------- Gmail (solo lectura)
def _b64(texto):
    import base64
    return base64.urlsafe_b64encode(texto.encode()).decode().rstrip("=")


class _GmailFalso:
    """Imita la API de Gmail con dos hilos."""
    def __init__(self):
        cab = lambda de, asunto: [{"name": "From", "value": de}, {"name": "Subject", "value": asunto},
                                  {"name": "Cc", "value": "yo@census.ec"}, {"name": "Date", "value": "Mon, 23 Nov 2026"}]
        self.hilos = {
            "h1": {"messages": [
                {"id": "m1", "snippet": "Adjunto propuesta", "payload": {"headers": cab("pmora@census.ec", "Propuesta X"),
                 "mimeType": "multipart/mixed", "parts": [
                     {"mimeType": "text/plain", "body": {"data": _b64("Honorario USD 1.000 + IVA")}},
                     {"mimeType": "application/pdf", "filename": "propuesta.pdf", "body": {"size": 1200}}]}},
                {"id": "m2", "snippet": "Aceptamos", "payload": {"headers": cab("cliente@x.com", "RE: Propuesta X"),
                 "mimeType": "text/html", "body": {"data": _b64("<p>Aceptamos&nbsp;la propuesta</p>")}}}]},
        }
        self.q = None

    def users(self):
        return self

    def threads(self):
        return self

    def getProfile(self, userId):
        return _Ejecutar({"emailAddress": "buzon@census.ec"})

    def list(self, userId, q, maxResults):
        self.q = q
        return _Ejecutar({"threads": [{"id": "h1"}]})

    def get(self, userId, id, **_):
        return _Ejecutar(self.hilos[id])


class _Ejecutar:
    def __init__(self, r):
        self.r = r

    def execute(self):
        return self.r


def test_gmail_solo_lectura_y_resumen():
    from core import gmail
    assert gmail.ALCANCE == ["https://www.googleapis.com/auth/gmail.readonly"]
    svc = _GmailFalso()
    hilos = gmail.buscar(gmail.consulta_propuestas_en_copia(15), 10, svc)
    assert svc.q.startswith("cc:me subject:(propuesta OR propuestas) newer_than:15d")
    h = hilos[0]
    assert h["asunto"] == "Propuesta X" and h["enviado_por"] == "pmora@census.ec"
    assert h["mensajes"] == 2 and h["ultimo_de"] == "cliente@x.com"
    hilo = gmail.leer_hilo("h1", svc)
    m1, m2 = hilo["mensajes"]
    assert m1["cuerpo"] == "Honorario USD 1.000 + IVA" and m1["adjuntos"][0]["nombre"] == "propuesta.pdf"
    assert m2["cuerpo"] == "Aceptamos la propuesta"
    assert gmail.cuenta(svc) == "buzon@census.ec"
    # propuestas nuevas: el hilo empezó dentro del periodo y el cliente respondió
    from email.utils import format_datetime
    from datetime import datetime, timedelta, timezone
    for m in svc.hilos["h1"]["messages"]:
        for c in m["payload"]["headers"]:
            if c["name"] == "Date":
                c["value"] = format_datetime(datetime.now(timezone.utc) - timedelta(days=3))
    nuevas = gmail.propuestas_nuevas(30, 10, svc)
    assert len(nuevas) == 1 and nuevas[0]["respondida"] is True
    assert gmail.propuestas_nuevas(2, 10, svc) == []       # empezó hace 3 días: fuera de un periodo de 2


def test_gmail_sin_token(tmp_path, monkeypatch):
    from core import gmail
    monkeypatch.setenv("GMAIL_TOKEN_FILE", str(tmp_path / "no_existe.json"))
    pytest.importorskip("googleapiclient")
    with pytest.raises(gmail.GmailError):
        gmail.servicio()


def test_conector_gmail_remoto_rutas():
    pytest.importorskip("mcp")
    from importlib.metadata import version
    if int(version("mcp").split(".")[0]) >= 2:
        pytest.skip("el conector remoto usa el SDK mcp 1.x (adapters/mcp/requirements.txt)")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapters" / "mcp"))
    from starlette.testclient import TestClient
    from servidor_remoto import crear_app
    from gmail_server import servidor
    token = "x" * 40
    with TestClient(crear_app(token, None, servidor)) as c:
        assert c.get("/salud").text == "ok"
        assert c.get("/mcp/otro").status_code == 404


def test_gmail_lee_adjuntos():
    import base64, io
    from core import gmail
    from pptx import Presentation
    from pptx.util import Inches
    prs = Presentation()
    lam = prs.slides.add_slide(prs.slide_layouts[5])
    lam.shapes.title.text = "Honorarios"
    tabla = lam.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(6), Inches(1)).table
    tabla.cell(1, 0).text, tabla.cell(1, 1).text = "Devolución IVA", "5 % + IVA"
    b = io.BytesIO(); prs.save(b)
    import pymupdf
    pdf = pymupdf.open(); pdf.new_page().insert_text((72, 72), "Honorario fijo USD 3.500"); datos_pdf = pdf.tobytes()
    enc = lambda d: base64.urlsafe_b64encode(d).decode().rstrip("=")
    mensaje = {"id": "m9", "payload": {"mimeType": "multipart/mixed", "parts": [
        {"partId": "1", "mimeType": "text/plain", "body": {"data": enc(b"Adjunto propuesta")}},
        {"partId": "2", "filename": "propuesta.pptx", "mimeType": "application/vnd.openxmlformats",
         "body": {"attachmentId": "A1", "size": len(b.getvalue())}},
        {"partId": "3", "filename": "honorarios.pdf", "mimeType": "application/pdf",
         "body": {"data": enc(datos_pdf), "size": len(datos_pdf)}}]}}

    class Svc(_GmailFalso):
        def messages(self):
            return self
        def attachments(self):
            return self
        def get(self, userId, id=None, messageId=None, **_):
            if messageId:
                return _Ejecutar({"data": enc(b.getvalue())})
            return _Ejecutar(mensaje if id == "m9" else self.hilos[id])

    svc = Svc()
    adj = gmail.resumen_mensaje(mensaje, con_cuerpo=True)["adjuntos"]
    assert [(a["nombre"], a["id_adjunto"], a["id_mensaje"]) for a in adj] == [
        ("propuesta.pptx", "2", "m9"), ("honorarios.pdf", "3", "m9")]
    r = gmail.leer_adjunto("m9", "2", svc)          # por partId: el attachmentId de Gmail cambia en cada consulta
    assert r["formato"] == "pptx" and "Devolución IVA | 5 % + IVA" in r["texto"]
    r = gmail.leer_adjunto("m9", "3", svc)
    assert r["formato"] == "pdf" and "Honorario fijo USD 3.500" in r["texto"]
    with pytest.raises(gmail.GmailError):
        gmail.texto_de_archivo("x.zip", b"x")


# ----------------------------------------------------------------- bandeja del CRM
def test_bandeja_arma_cuerpo_v4():
    from core import bandeja
    hilo = {"id_hilo": "H1", "mensajes": [
        {"id": "m1", "de": "Christel <c.koehn@censusconsultores.com.ec>",
         "para": "Cliente <gerencia@empresa.com>", "cc": "Priscila <p.rodriguez@censusconsultores.com.ec>",
         "fecha": "Thu, 19 Nov 2026 10:59:23 -0500", "asunto": "Propuesta de servicios laborales – EMPRESA S.A.",
         "cuerpo": "Adjuntamos nuestra propuesta por USD 1.000 + IVA mensual.",
         "adjuntos": [{"nombre": "Propuesta.pdf", "tipo": "application/pdf", "id_adjunto": "1", "id_mensaje": "m1"}]},
        {"id": "m2", "de": "Cliente <gerencia@empresa.com>", "para": "c.koehn@censusconsultores.com.ec", "cc": "",
         "fecha": "Wed, 25 Nov 2026 12:10:51 -0500", "asunto": "Re: Propuesta", "cuerpo": "Gracias, lo revisamos.",
         "adjuntos": []}]}
    leer = lambda idm, ida: {"texto": "Honorario fijo USD 1.000", "recortado": False}
    c = bandeja.armar_hilo(hilo, leer)
    assert c["id_hilo"] == "H1" and c["enviada_por"] == "c.koehn@censusconsultores.com.ec"
    assert c["fecha_envio"] == "2026-11-19" and c["respondida"] is True
    assert c["mensajes"][0]["para"] == ["gerencia@empresa.com"]
    assert c["mensajes"][0]["cc"] == ["p.rodriguez@censusconsultores.com.ec"]
    a0 = c["mensajes"][0]["adjuntos"][0]
    assert a0["texto"] == "Honorario fijo USD 1.000" and a0["nombre"] == "Propuesta.pdf"
    assert "contenido_base64" not in a0           # v4: el archivo NO va en el JSON del hilo
    assert c["mensajes"][1]["id"] == "m2" and c["mensajes"][1]["adjuntos"] == []
    assert c["sugerencia"]["cliente"] == "EMPRESA S.A." and "1.000" in c["sugerencia"]["honorario"]


def test_bandeja_sugerencia_calidad():
    """Reglas de calidad: no deducir cliente de correos gratuitos; honorario solo con monto real."""
    from core import bandeja
    # Cliente desde dominio gratuito (gerente@hotmail.com) → NO se deduce «HOTMAIL», queda vacío.
    s = bandeja._sugerencia("Propuesta de servicios", ["gerente@hotmail.com"], ["Saludos"])
    assert s["cliente"] == ""
    # Destinatario con dominio de empresa → sí se deduce.
    s = bandeja._sugerencia("Propuesta de servicios", ["gerencia@acme.com"], ["Saludos"])
    assert s["cliente"] == "ACME"
    # Honorario: «USD.» sin cifra → vacío; con monto real → se captura.
    assert bandeja._sugerencia("P", [], ["El valor es USD. por definir"])["honorario"] == ""
    assert "1.200" in bandeja._sugerencia("P", [], ["Honorario USD 1.200 + IVA"])["honorario"]
    # servicio y ruc siempre vacíos (los decide el humano).
    assert s["servicio"] == "" and s["ruc"] == ""


def test_bandeja_envia_y_maneja_errores(monkeypatch):
    from core import bandeja
    monkeypatch.setenv("REV_CORREO_COM", "clave-de-prueba")

    class Resp:
        def __init__(self, code, cuerpo): self.status_code, self._c = code, cuerpo
        def json(self): return self._c
        def raise_for_status(self):
            if self.status_code >= 400:
                raise AssertionError("no debería")

    class Sesion:
        def __init__(self, resp): self.resp, self.visto = resp, {}
        def post(self, url, data, headers, timeout):
            self.visto = {"url": url, "key": headers["X-Api-Key"], "data": data}
            return self.resp

    s = Sesion(Resp(201, {"estado": "creada", "id": 5, "mensajes_nuevos": 2}))
    r = bandeja.enviar_cuerpo({"id_hilo": "H1", "mensajes": []}, s)
    assert r["estado"] == "creada" and s.visto["key"] == "clave-de-prueba"
    assert "censusconsultores.com.ec" in s.visto["url"]

    with pytest.raises(bandeja.BandejaError) as e:
        bandeja.enviar_cuerpo({"id_hilo": "H1"}, Sesion(Resp(401, {})))
    assert str(e.value).startswith("401")

    with pytest.raises(bandeja.BandejaError) as e:
        bandeja.enviar_cuerpo({"id_hilo": "H1"}, Sesion(Resp(503, {})))
    assert str(e.value).startswith("503")


def test_bandeja_sin_clave(monkeypatch):
    from core import bandeja
    monkeypatch.delenv("REV_CORREO_COM", raising=False)
    with pytest.raises(bandeja.BandejaError):
        bandeja.enviar_cuerpo({"id_hilo": "H1", "mensajes": []})


def test_bandeja_subir_adjunto_multipart(monkeypatch):
    """v4 sección 7: el archivo se sube aparte por multipart al endpoint …/adjuntos."""
    from core import bandeja
    monkeypatch.setenv("REV_CORREO_COM", "clave-de-prueba")

    class Resp:
        def __init__(self, code, cuerpo): self.status_code, self._c = code, cuerpo
        def json(self): return self._c
        def raise_for_status(self):
            if self.status_code >= 400:
                raise AssertionError("no debería")

    class Sesion:
        def __init__(self, resp): self.resp, self.visto = resp, {}
        def post(self, url, data=None, files=None, headers=None, timeout=None):
            self.visto = {"url": url, "data": data, "files": files, "key": headers["X-Api-Key"]}
            return self.resp

    s = Sesion(Resp(201, {"estado": "guardado"}))
    r = bandeja.subir_adjunto("H1", "m1", "Propuesta.pdf", b"%PDF-1.4 ...", s)
    assert r["estado"] == "guardado"
    assert s.visto["url"].endswith("/adjuntos") and s.visto["key"] == "clave-de-prueba"
    assert s.visto["data"] == {"id_hilo": "H1", "id_mensaje": "m1", "nombre": "Propuesta.pdf"}
    assert s.visto["files"]["archivo"][0] == "Propuesta.pdf"

    # 200 sin cambios (idempotente)
    r = bandeja.subir_adjunto("H1", "m1", "Propuesta.pdf", b"x", Sesion(Resp(200, {"estado": "sin_cambios"})))
    assert r["estado"] == "sin_cambios"

    # 415 tipo no aceptado → se omite (queda solo el texto), no lanza
    r = bandeja.subir_adjunto("H1", "m1", "escaneo.bmp", b"x", Sesion(Resp(415, {})))
    assert r["estado"] == "omitido"

    # macros: se descarta antes de llamar al servidor
    r = bandeja.subir_adjunto("H1", "m1", "plantilla.xlsm", b"x", Sesion(Resp(201, {})))
    assert r["estado"] == "omitido" and r["http"] == 0

    # > 20 MB: se descarta antes de llamar al servidor
    r = bandeja.subir_adjunto("H1", "m1", "grande.pdf", b"Z" * (bandeja.MAX_ARCHIVO + 1), Sesion(Resp(201, {})))
    assert r["estado"] == "omitido" and r["http"] == 0

    # 401 → sí lanza (no reintentar)
    with pytest.raises(bandeja.BandejaError) as e:
        bandeja.subir_adjunto("H1", "m1", "a.pdf", b"x", Sesion(Resp(401, {})))
    assert str(e.value).startswith("401")
