"""
Ventas detectadas en la codificación de Oracle (Gustavo, 03/12/2026). Sustituyen al Google Form de ventas.

En cada pasada de agenda_vivo (y en la del cierre de las 22:00), con la consola ya abierta:
  1. Mantenimientos de hoy Completados que aún no se han leído (?type=ventas-leidas), como mucho MAX_FICHAS por pasada.
  2. Se lee su ficha (ofs_rm_prueba.leer_varias) y se mandan sus líneas AMPL con causa 0006 (?type=ventas-detectadas).
     El Apps Script se queda con las que son referencias de venta (REF!M:P de la hoja de ventas) y devuelve las nuevas.
     El Apps Script la escribe ya en REG_VENTAS (registro automático, salvo que ya esté por el Form).
  3. Aviso push al técnico por cada venta registrada, por si tiene que corregir algo en la app.
A las 19:00 (L-S, tarea "ventas_resumen", sin abrir Oracle): push a cada técnico con las ventas registradas hoy.

Solo viajan números de mantenimiento e instalación, matrícula, panel y referencias: nada del cliente.
Las capturas de pantalla que haga leer_varias si algo falla se quedan en memoria y se descartan.
"""

import re

# Tiempo de lectura de fichas por pasada (~3,7 s por ficha en la Lambda, que corta a los 600 s):
# de día 180 s (~45 fichas), en el cierre de las 21:00 360 s (~95; deja margen para subir la producción), que recoge lo que quedó del día.
SEGUNDOS = {False: 180, True: 360}
LOTE = 10
URL_APP = "./?ventas=1"
# Margen desde la "Hora de Fin" antes de leer la ficha (Gustavo, 10/12/2026): un mantenimiento se leyó 22 min después
# de cerrarlo y aún no tenía codificada la venta (quedó SIN VENTA y el técnico la metió a mano). En el cierre se lee todo.
MARGEN_MIN = 30


def _hora_min(h):
    m = re.match(r"\s*(\d{1,2})[:.](\d{2})", str(h or ""))
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def _completados(csvs, filas_de, ahora_min=None):
    """Completados; con ahora_min (minutos del día, hora de Madrid), solo los que acabaron hace MARGEN_MIN o más."""
    out = []
    for n, r in filas_de(csvs):
        if str(r.get("Estado TOA") or "").strip() != "Completado":
            continue
        fin = _hora_min(r.get("Hora de Fin"))
        if ahora_min is not None and fin is not None and ahora_min - fin < MARGEN_MIN:
            continue                      # recién cerrado: se lee en una pasada siguiente
        mat = str(r.get("Técnico") or "").strip().upper()
        if mat:
            out.append({"n": n, "mat": mat, "inst": str(r.get("Número de Instalación") or "").strip()})
    return out


def _lineas_venta(ficha):
    items = []
    for c in ficha.get("codificaciones") or []:
        ref = str(c.get("ID ITEM") or "").strip().upper()
        if c.get("RESOLUCION") == "AMPL" and str(c.get("CAUSA") or "").strip() == "0006" and ref:
            try:
                cant = int(float(str(c.get("NUMERO ITEMS") or "1").replace(",", ".")))
            except ValueError:
                cant = 1
            items.append({"ref": ref, "cant": max(cant, 1)})
    return items


# Ventas de VaP (Gustavo, 04/12/2026): lo que vende VaP por teléfono no cuenta ni al técnico ni a la empresa; solo
# cuenta lo que el técnico amplíe a mayores. Se reconocen por el texto de la actividad ("***VAP NBA***",
# "*VAP VENCIMIENTO*"...), que dice qué aceptó el cliente: "N UNIDADES ... CON AUMENTO EN CUOTA DE X", "Y CUOTA X",
# "INCREMENTO EN CUOTA X", ", CUOTA X". La referencia del texto no siempre es la codificada (texto DI1CIX3,
# codificada DI1CI3V3), así que el Apps Script quita de la venta, por cada línea del texto, las unidades de la misma
# cuota (antes las que nombra el texto). Si el texto no dice ninguna cuota: VaP = lo codificado que nombra el texto
# y, si no nombra nada de lo codificado, toda la ampliación.
# No todas las campañas de VaP ponen "*VAP" (Verisure anuló 63 ventas del 27/10 al 21/12 por ser de VaP; 56 se
# registraron como nuestras): "****MADISON RESIDENCIAL****", "NBA_OUT_MADISON", "***INBOUND RESALES***", "***NBA***",
# "VAP NATURALES", "VENCIMIENTO FINANCIACION", "CLIENTE ACEPTA...", "REFERENCIAS A CODIFICAR", "LLAMAR AL 68033".
# Probado el 24/12/2026 con las fichas: reconoce 53 de las 63 y ninguna de 80 ventas normales de técnicos.
_RE_VAP = re.compile(r"\bVAP\b|\b680\d\d\b|MADISON|\bNBA|INBOUND|RESALES|CLIENTE ACEPTA|REFERENCIAS? A CODIFICAR"
                     r"|CODIFICAR CON REFERENCIA|PACK CON REFERENCIA|DUDAS CON LA VENTA|VENCIMIENTO FINANCIACI"
                     r"|MODELO (?:DE )?PAGO|PAGO INICIAL")
_RE_CUOTA = re.compile(r"(?:((?:AUMENTO|SUBIDA)\s+(?:EN|DE)\s+(?:LA\s+)?CUOTA\s+DE)|INCREMENTO\s+(?:EN|DE)\s+(?:LA\s+)?CUOTA"
                       r"|\bY\s+CUOTA|[,.]\s*CUOTA)\s*(?:DE\s*)?:?\s*(\d+(?:[.,]\d+)?)")
_RE_UNID = re.compile(r"\b(\d{1,2})\s+UNIDAD")
_RE_REF = re.compile(r"\b(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{5,10}\b")
_RE_SIGUIENTE = re.compile(r"PAGO INICIAL|\+\s*\*|CLIENTE ACEPTA")


def _vap(ficha):
    """None si no es de VaP; si lo es, {"lineas": [{"cuota", "cant", "refs"}], "refs": [todas las del texto]}."""
    texto = str(ficha.get("texto_actividad") or "").upper()
    pet = texto.split("**** MANT:")[0]
    if not _RE_VAP.search(pet):
        return None
    ms = list(_RE_CUOTA.finditer(pet))
    lineas = []
    for i, m in enumerate(ms):
        cuota = float(m.group(2).replace(",", "."))
        antes = pet[ms[i - 1].end() if i else 0:m.start()]
        despues = pet[m.end():ms[i + 1].start() if i + 1 < len(ms) else len(pet)]
        corte = _RE_SIGUIENTE.search(despues)
        despues = despues[:corte.start()] if corte else despues
        # "1 UNIDADES PANEL ... AUMENTO EN CUOTA DE 5" (las unidades van antes de la cuota) o
        # "PAGO INICIAL 0EU Y CUOTA 7EU + IVA. REFERENCIAS A CODIFICAR 1 UNIDAD X/Y" (van después)
        u = _RE_UNID.findall(antes) if m.group(1) else _RE_UNID.findall(despues)[:1]
        # Las referencias de cada línea van del mismo lado que sus unidades: con "AUMENTO EN CUOTA DE" van antes
        # (si se cogía también lo de después, la línea de la cerradura se llevaba las refs de la cámara siguiente
        # y la cerradura VaP quedaba como venta; caso del 04/12/2026)
        refs = _RE_REF.findall(antes) if m.group(1) else []
        refs = refs or _RE_REF.findall(antes + " " + despues)
        if cuota > 0:
            lineas.append({"cuota": cuota, "cant": int(u[-1]) if u else 1, "refs": sorted(set(refs))})
    return {"lineas": lineas, "refs": sorted(set(_RE_REF.findall(pet)))}


def detectar(page, csvs, hoy, post, clave, filas_de, cierre=False):
    """Lee las fichas nuevas y devuelve la lista de avisos push de las ventas nuevas."""
    import time
    from datetime import datetime
    from zoneinfo import ZoneInfo

    import ofs_rm_prueba

    leidos = set(post("ventas-leidas", {"key": clave, "dia": hoy}).get("leidos") or [])
    ahora = datetime.now(ZoneInfo("Europe/Madrid"))
    ahora_min = None if cierre else ahora.hour * 60 + ahora.minute
    nuevos = [x for x in _completados(csvs, filas_de, ahora_min) if x["n"] not in leidos]
    errores, fichas, lote = [], {}, []
    fin = time.monotonic() + SEGUNDOS[bool(cierre)]
    # Por lotes de 10 hasta agotar el tiempo de la pasada (lo que no da tiempo, en la siguiente).
    # Aunque no haya nuevos se llama a ventas-detectadas: en cada pasada quita los duplicados con el Form
    while len(lote) < len(nuevos) and time.monotonic() < fin:
        trozo = nuevos[len(lote):len(lote) + LOTE]
        fichas.update(ofs_rm_prueba.leer_varias(page, [x["n"] for x in trozo], [], errores, hilos=1, directo=True))
        lote += trozo
    filas = []
    for x in lote:
        f = fichas.get(x["n"])
        if f == "no visible":
            filas.append(dict(x, panel="", items=[]))
        elif isinstance(f, dict):
            filas.append(dict(x, panel=str(f.get("grupo_panel") or "").strip().upper(), items=_lineas_venta(f),
                              vap=_vap(f)))
    res = post("ventas-detectadas", {"key": clave, "dia": hoy, "filas": filas})
    ventas = res.get("ventas") or []
    import ficha_directa
    print(f"[ventas] {ficha_directa.resumen()} (acumulado de la pasada)")
    print(f"[ventas] {len(filas)} fichas leídas de {len(nuevos)} nuevas ({len(errores)} sin leer): "
          f"{len(ventas)} con venta; {res.get('duplicados', 0)} filas del Form repetidas borradas")
    # Las de un mantenimiento de VaP no se registran solas: el técnico las revisa en la app (Gustavo, 18/12/2026)
    return [{"mat": v["mat"], "id": "venta:" + v["n"], "url": URL_APP,
             "titulo": f"🛒 Venta por revisar (VaP) · Mto {v['n']}" if v.get("revisar")
             else f"🛒 Venta registrada · Mto {v['n']}",
             "cuerpo": f"Es un mantenimiento de VaP: lo que vendió VaP no cuenta. Si ampliaste algo más ({v['texto']}), "
                       "confírmalo en la app; si no, edítala y déjala sin equipos." if v.get("revisar")
             else f"{v['texto']}. Ya está en el registro de ventas (no hace falta el Form). "
                  "Si algo no cuadra, corrígela en la app."} for v in ventas]


def _n(x):
    return f"{x:.1f}".rstrip("0").rstrip(".").replace(".", ",")


def resumen(dia=None):
    """Push de las 19:00 con las ventas de hoy de cada técnico que haya vendido algo."""
    from datetime import datetime
    import agenda_vivo

    dia = dia or datetime.now(agenda_vivo.TZ).date().isoformat()
    por_mat = agenda_vivo._post("ventas-hoy", {"key": agenda_vivo._clave(), "dia": dia}).get("porMat") or {}
    avisos = []
    for mat, t in por_mat.items():
        refs = ", ".join(t.get("refs") or [])
        refs = refs if len(refs) <= 120 else refs[:119] + "…"
        avisos.append({"mat": mat, "id": "ventas-dia:" + dia, "url": URL_APP,
                       "titulo": f"🛒 Hoy: {t['n']} {'venta' if t['n'] == 1 else 'ventas'} · {_n(t['valor'])} para la conversión",
                       "cuerpo": f"{refs}. {_n(t['eur'])} € sin IVA. Mira el registro del mes en la app."})
    r = agenda_vivo.enviar_avisos(avisos) if avisos else {}
    print(f"[ventas] resumen {dia}: {len(avisos)} técnicos con ventas; {r.get('entregados', 0)} avisos entregados, "
          f"{r.get('sinAparato', 0)} sin avisos activados")
