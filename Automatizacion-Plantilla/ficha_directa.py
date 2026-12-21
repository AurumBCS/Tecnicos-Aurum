"""
Fichas de Oracle por petición directa (19/12/2026): ~0,3 s por ficha en vez de ~3,4 s por pantalla.

Cómo funciona: la primera ficha de cada sesión se lee por pantalla como siempre (ofs_rm_prueba._leer). Mientras,
se apuntan las dos peticiones que hace la consola por dentro al abrirla:
  - la búsqueda (m=search&a=search), que da el aid, pid y fecha de la actividad;
  - la carga de la actividad (m=sync&a=write con requestedAid), cuya respuesta trae la ficha en delta.Activity[aid].
Las siguientes fichas se piden repitiendo esas dos peticiones con el número de cada una (mismas cabeceras y
token de la sesión abierta, dentro del mismo navegador: no hay sesión nueva en Oracle).

Si algo no cuadra (sin resultado en la búsqueda, respuesta rara, varias fallidas seguidas) se devuelve None y esa
ficha se lee por pantalla: nunca se pierde una ficha por usar este camino. FICHAS_DIRECTAS=0 lo apaga.

Comprobado el 19/12/2026 contra la lectura por pantalla con 31 + 30 fichas: codificaciones, texto, grupo de panel,
venta calculada, VaP, contadores del histórico del cliente iguales. Lo que la respuesta no trae igual que la
pantalla (tipo en español, hora "Inicio - Fin", historial atípico) sale del CSV del día, idéntico a la pantalla.

La respuesta trae datos del cliente (nombre, teléfonos, dirección): aquí solo se copian los campos de la ficha que
ya daba la lectura por pantalla (ficha_ofs.extraer_ficha), con el texto libre pasado por ficha_ofs.limpiar.
"""

import html
import os
import re
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode

import ficha_ofs

# Campos de delta.Activity (números de propiedad de Oracle), mirados el 19/12/2026
CAMPO = {
    "codificaciones": "152", "texto_actividad": "155", "zonas": "186", "historico": "187",
    "estado": "167", "apertura": "203", "fecha_instalacion": "184", "grupo_panel": "198", "panel": "165",
    "version_panel": "182", "operador": "159", "tipo": "324",
    "hist_bajas": "1043", "hist_customer": "1029", "hist_reclamaciones": "1025",
    "hist_incumplimientos": "1023", "hist_quejas": "1031",
}
# Del CSV del día (la respuesta trae el tipo a veces en inglés y no trae el historial atípico)
DEL_CSV = {"tipo": "Tipo de Actividad", "inicio_fin": "Inicio - Fin", "historial_atipico": "Historial atípico",
           "duracion": "Duración de la Actividad", "tipologia": "Tipología de visita", "tecnico": "Técnico"}
FALLOS_PARA_APAGAR = 3

_cap = {}             # peticiones apuntadas: {"search": (url, cuerpo, cabeceras), "write": (url, campos, cabeceras)}
_escuchando = set()   # páginas con el escuchador puesto
_estado = {"fallos": 0, "apagado": False, "leidas": 0, "a_pantalla": 0, "otra_empresa": 0}


def activo():
    return os.environ.get("FICHAS_DIRECTAS", "1") != "0" and not _estado["apagado"]


def listo():
    return activo() and "search" in _cap and "write" in _cap


def _sin_longitud(cab):
    return {k: v for k, v in cab.items() if k.lower() not in ("content-length", "content-type")}


def _multipart(cuerpo):
    return {m.group(1): m.group(2)
            for m in re.finditer(r'name="([^"]+)"\r?\n\r?\n(.*?)\r?\n--', cuerpo or "", re.S)}


def escuchar(page):
    """Apunta la búsqueda y la carga de ficha que haga la consola (en la siguiente lectura por pantalla)."""
    if id(page) in _escuchando:
        return

    def al_pedir(r):
        try:
            u, datos = r.url, r.post_data or ""
            if "m=search" in u and "a=search" in u and "searchValue" in datos:
                _cap["search"] = (u, parse_qsl(datos, keep_blank_values=True), _sin_longitud(r.headers))
            elif "m=sync" in u and "a=write" in u and "requestedAid" in datos:
                campos = _multipart(datos)
                if campos.get("requestedAid"):
                    _cap["write"] = (u, campos, _sin_longitud(r.headers))
        except Exception:
            pass

    page.on("request", al_pedir)
    _escuchando.add(id(page))


class _Tabla(HTMLParser):
    """Tablas HTML de Oracle. Ojo: la celda NUMERO ITEMS viene sin cerrar (<td>1<td/>...): una celda nueva cierra
    la que esté abierta."""

    def __init__(self):
        super().__init__()
        self.filas, self.celda = [], None

    def _cerrar(self):
        if self.celda is not None and self.filas:
            self.filas[-1].append(re.sub(r"\s+", " ", self.celda).strip())
        self.celda = None

    def handle_starttag(self, tag, a):
        if tag == "tr":
            self._cerrar()
            self.filas.append([])
        elif tag in ("td", "th"):
            self._cerrar()
            self.celda = ""
        elif tag == "br" and self.celda is not None:
            self.celda += " "

    def handle_startendtag(self, tag, a):
        if tag in ("td", "th") and self.filas:
            self._cerrar()
            self.filas[-1].append("")
        elif tag == "br" and self.celda is not None:
            self.celda += " "

    def handle_endtag(self, tag):
        if tag in ("td", "th"):
            self._cerrar()

    def handle_data(self, d):
        if self.celda is not None:
            self.celda += d


def _tabla(v):
    t = _Tabla()
    t.feed(str(v or ""))
    t.close()
    t._cerrar()
    if not t.filas:
        return []
    cab = t.filas[0]
    return [dict(zip(cab, f)) for f in t.filas[1:] if any(f)]


def _texto(v):
    v = re.sub(r"<br\s*/?>", " ", str(v or ""), flags=re.I)
    return ficha_ofs.limpiar(html.unescape(re.sub(r"<[^>]+>", " ", v)))


def _ficha(act, numero, fila_csv):
    """Misma forma que ficha_ofs.extraer_ficha, solo con los campos que esta ya daba."""
    ficha = {clave: "" for clave in ficha_ofs.CAMPOS.values()}
    for clave in ("estado", "apertura", "fecha_instalacion", "grupo_panel", "panel", "version_panel", "operador",
                  "tipo", "hist_bajas", "hist_customer", "hist_reclamaciones", "hist_incumplimientos", "hist_quejas"):
        ficha[clave] = str(act.get(CAMPO[clave]) or "").strip()
    ficha["numero"] = numero
    for clave, col in DEL_CSV.items():
        v = str((fila_csv or {}).get(col) or "").strip()
        if v or clave not in ficha:
            ficha[clave] = v
    tec = re.match(r"(?:E-[A-Z]+-)?([A-Z0-9]+)", ficha.get("tecnico", "").upper())
    ficha["tecnico"] = tec.group(1) if tec else ""
    actividad = _texto(act.get(CAMPO["texto_actividad"]))
    ficha["texto_actividad"] = actividad
    obs = re.search(r"Observaciones:\s*(.*?)(?:\*{4}|$)", actividad)
    ficha["observaciones_tecnico"] = obs.group(1).strip() if obs else ""
    ficha["zonas"] = [{k: f.get(k, "") for k in ("ID", "TIPO", "DETECTOR", "DESCRIPCION")}
                      for f in _tabla(act.get(CAMPO["zonas"]))]
    ficha["codificaciones"] = [
        {k: f.get(k, "") for k in ("RAZON", "PROBLEMA", "CAUSA", "RESOLUCION", "ID ITEM", "NUMERO ITEMS", "ZONA RESOLUCION")}
        for f in _tabla(act.get(CAMPO["codificaciones"]))]
    ficha["historico"] = [
        {"razon": f.get("RAZON", ""), "texto": ficha_ofs.limpiar(f.get("TEXTO", "")), "apertura": f.get("APERTURA", ""),
         "cierre": f.get("CIERRE", ""), "tecnico": f.get("TECNICO", ""), "estado": f.get("ESTADO", "")}
        for f in _tabla(act.get(CAMPO["historico"]))]
    ficha["directa"] = True
    return ficha


def _fallo(numero, motivo):
    _estado["fallos"] += 1
    _estado["a_pantalla"] += 1
    print(f"[directa] {numero}: {motivo}; se lee por pantalla", flush=True)
    if _estado["fallos"] >= FALLOS_PARA_APAGAR and not _estado["apagado"]:
        _estado["apagado"] = True
        print(f"[directa] {FALLOS_PARA_APAGAR} fallos seguidos: el resto de fichas de esta tarea, por pantalla",
              flush=True)
    return None


def leer(page, numero, fila_csv=None):
    """Ficha (dict), "no visible" (otra empresa) o None si hay que leerla por pantalla."""
    if not listo():
        return None
    try:
        url, cuerpo, cab = _cap["search"]
        datos = urlencode([(k, numero if k == "searchValue" else v) for k, v in cuerpo])
        r = page.request.post(url, data=datos, timeout=30000, headers=dict(
            cab, **{"content-type": "application/x-www-form-urlencoded; charset=UTF-8"}))
        if not r.ok:
            return _fallo(numero, f"búsqueda HTTP {r.status}")
        grupos = r.json()
        if not isinstance(grupos, list):
            return _fallo(numero, "búsqueda con respuesta rara")
        todas = [f for g in grupos for f in ((g or {}).get("value") or {}).get("rows", []) or []]
        filas = [f for f in todas if re.search(rf"(?<!\d){numero}(?!\d)", str(f.get("identifier", "")))]
        if not todas and any(str((g or {}).get("key")) == "appt_number" for g in grupos):
            # Búsqueda válida (Oracle contesta con sus grupos de búsqueda: número, cliente, teléfono...; con la sesión
            # caída no devuelve esa lista) y sin ningún resultado: es de otra empresa, igual que cuando la pantalla no
            # la encuentra.
            # Antes se buscaba por pantalla y se esperaban 20 s para lo mismo (21/12/2026).
            _estado["otra_empresa"] += 1
            return "no visible"
        if len(filas) != 1:
            # 2 o más, o resultados que no son ese número: no se elige a ciegas. Lo decide la pantalla.
            _estado["a_pantalla"] += 1
            return None
        f = filas[0]
        url, campos, cab = _cap["write"]
        campos = dict(campos, requestedAid=str(f["aid"]), requestedDate=str(f["date"]),
                      pid=str(f["pid"]), date=str(f["date"]))
        r = page.request.post(url, multipart=campos, headers=cab, timeout=30000)
        if not r.ok:
            return _fallo(numero, f"ficha HTTP {r.status}")
        act = ((r.json().get("delta") or {}).get("Activity") or {}).get(str(f["aid"])) or {}
        if str(act.get("appt_number") or "").strip() != numero:
            return _fallo(numero, "la respuesta no trae esa actividad")
        _estado["fallos"] = 0
        _estado["leidas"] += 1
        return _ficha(act, numero, fila_csv)
    except Exception as e:
        return _fallo(numero, e.__class__.__name__)


def resumen():
    return (f"{_estado['leidas']} fichas por petición directa, {_estado['otra_empresa']} de otra empresa, "
            f"{_estado['a_pantalla']} por pantalla")
