"""
Quién puede hacer un mantenimiento que se sale de franja (Gustavo, 27/11/2026).

En cada pasada de agenda_vivo, para cada aviso "En riesgo" o "Fuera de franja" al JE se buscan
técnicos de Aurum con hueco para hacerlo, solo en el mismo bucket de trabajo (grupo de Oracle) o,
si no hay nadie, en un bucket colindante (buckets_colindantes.json, editable a mano).

Todo sale del CSV de la consola que agenda_vivo ya descarga (hora de inicio y fin previstas,
duración, tiempo de viaje, zona de trabajo). No se usan coordenadas ni datos de clientes: solo
matrículas, horas y nombres de zona.

Cómo se calcula el hueco de un técnico (desde ahora hasta el fin de su jornada):
  - ocupado por lo Iniciado (hasta su hora de fin, o al menos 15 min más si ya se ha pasado) y por
    lo Pendiente (desde que tiene que salir: hora de inicio menos el viaje, hasta su hora de fin);
  - el mantenimiento le cabe en un hueco si, llegando con VIAJE_* minutos de viaje, empieza antes
    de que acabe la franja (si es "En riesgo") y termina antes de que acabe el hueco;
  - fin de jornada: FIN_JORNADA (sábado FIN_SABADO), o más tarde si tiene trabajo previsto después;
  - no se sugiere a quien no trabaja hoy, a quien acabó hace más de 90 min y no tiene nada más
    (probablemente ya se ha ido), a quien tiene él mismo algo en riesgo, ni a quien trabaja hoy en
    otra provincia (los grupos mezclan técnicos prestados: se mira el prefijo de su zona de hoy),
    ni a los jefes de equipo.
"""

import csv
import io
import json
import re
from collections import Counter
from pathlib import Path

FIN_JORNADA = 18 * 60
FIN_SABADO = 14 * 60
VIAJE_MISMO = 20      # minutos de viaje supuestos dentro del mismo bucket
VIAJE_VECINO = 30     # y desde un bucket colindante
DURACION_DEF = 60     # si Oracle no trae duración
MAX_SUGERIDOS = 2
TABLA = Path(__file__).with_name("buckets_colindantes.json")


def _min(h):
    m = re.match(r"^\s*(\d{1,2}):(\d{2})", str(h or ""))
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def _hhmm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def _franja(ts):
    m = re.search(r"(\d{1,2})\D+(\d{1,2})", str(ts or ""))
    return (int(m.group(1)) * 60, int(m.group(2)) * 60) if m else None


def _provincia(zona):
    """'MD_Vicalvaro_03_100' -> 'MD'; 'Tenerife_Adeje_..' -> 'Tenerife'. FFVV_* no cuenta."""
    p = str(zona or "").split("_")[0].strip().upper()
    return "" if p in ("", "FFVV") else p


def colindantes():
    try:
        return json.loads(TABLA.read_text(encoding="utf-8")).get("colindantes", {})
    except Exception as e:
        print(f"[huecos] tabla de colindantes no leída: {e}")
        return {}


def rutas(csvs):
    """{mat: {grupo, provs, acts:[{n, e, ini, fin, viaje, dur, ts}]}} de todos los técnicos de hoy."""
    out = {}
    for grupo, texto in csvs:
        for r in csv.DictReader(io.StringIO(texto)):
            mat = str(r.get("Técnico") or "").strip().upper()
            if not mat:
                continue
            t = out.setdefault(mat, {"grupo": grupo, "provs": Counter(), "acts": []})
            prov = _provincia(r.get("Zona de Trabajo"))
            if prov:
                t["provs"][prov] += 1
            t["acts"].append({
                "n": str(r.get("Número de Mantenimiento") or "").strip(),
                "e": str(r.get("Estado TOA") or "").strip(),
                "ini": _min(r.get("Hora de Inicio")), "fin": _min(r.get("Hora de Fin")),
                "viaje": _min(r.get("Tiempo de viaje")) or 0,
                "dur": _min(r.get("Duración de la Actividad")),
                "ts": _franja(r.get("Timeslot") or r.get("Ventana de Servicio")),
                "prov": prov,
            })
    return out


def _en_riesgo(a, ahora):
    return a["e"] == "Pendiente" and a["ts"] and (ahora >= a["ts"][1] or (a["ini"] is not None and a["ini"] >= a["ts"][1]))


def huecos(t, ahora, sabado=False):
    """Huecos libres [(desde, hasta)] del técnico desde ahora, o None si no está disponible hoy."""
    acts = [a for a in t["acts"] if a["ini"] is not None]
    if not acts or any(_en_riesgo(a, ahora) for a in t["acts"]):
        return None
    ocupado = []
    for a in acts:
        fin = a["fin"] if a["fin"] is not None else a["ini"] + (a["dur"] or DURACION_DEF)
        if a["e"] == "Iniciado":
            ocupado.append((min(a["ini"], ahora), max(fin, ahora + 15)))
        elif a["e"] == "Pendiente":
            ocupado.append((a["ini"] - a["viaje"], fin))
    if not ocupado:
        # Sin nada abierto: solo si acaba de terminar (si no, seguramente ya se ha ido)
        ultimo = max((a["fin"] or a["ini"]) for a in acts if a["e"] == "Completado") if any(
            a["e"] == "Completado" for a in acts) else None
        if ultimo is None or ahora - ultimo > 90:
            return None
    fin_dia = max([FIN_SABADO if sabado else FIN_JORNADA] + [o[1] for o in ocupado])
    libres, cursor = [], ahora
    for desde, hasta in sorted(ocupado):
        if desde > cursor:
            libres.append((cursor, desde))
        cursor = max(cursor, hasta)
    if fin_dia > cursor:
        libres.append((cursor, fin_dia))
    return libres


def candidatos(n, rs, gente, ahora, sabado=False, tabla=None):
    """Hasta MAX_SUGERIDOS [{mat, nombre, vecino, llega, hueco}] para el mantenimiento n."""
    tabla = colindantes() if tabla is None else tabla
    duenio = next((m for m, t in rs.items() if any(a["n"] == n for a in t["acts"])), None)
    if not duenio:
        return []
    act = next(a for a in rs[duenio]["acts"] if a["n"] == n)
    grupo = rs[duenio]["grupo"]
    vecinos = set(tabla.get(grupo, []))
    prov = act["prov"] or (rs[duenio]["provs"].most_common(1) or [("", 0)])[0][0]
    dur = act["dur"] or DURACION_DEF
    fin_franja = act["ts"][1] if act["ts"] else None
    fuera = fin_franja is not None and ahora >= fin_franja
    jefes = {str(g.get("JDE") or "").strip().upper() for g in gente.values()}
    out = []
    for mat, t in rs.items():
        if mat == duenio or mat in jefes or (t["grupo"] != grupo and t["grupo"] not in vecinos):
            continue
        # Técnicos prestados: tiene que estar trabajando hoy en la misma provincia
        if prov and t["provs"] and t["provs"].most_common(1)[0][0] != prov:
            continue
        libres = huecos(t, ahora, sabado)
        if not libres:
            continue
        vecino = t["grupo"] != grupo
        viaje = VIAJE_VECINO if vecino else VIAJE_MISMO
        for desde, hasta in libres:
            llega = max(desde, ahora) + viaje
            if llega + dur > hasta:
                continue
            if not fuera and fin_franja is not None and llega >= fin_franja:
                continue
            g = gente.get(mat) or {}
            nombre = " ".join([str(g.get("Nombre(S)", "")).split(" ")[0],
                               str(g.get("Apellidos(S)", "")).split(" ")[0]]).strip() or mat
            out.append({"mat": mat, "nombre": nombre, "vecino": vecino,
                        "grupo": t["grupo"], "llega": llega, "hueco": (desde, hasta)})
            break
    out.sort(key=lambda c: (c["vecino"], c["llega"]))
    return out[:MAX_SUGERIDOS]


def texto(cands):
    if not cands:
        return "Nadie libre en su bucket ni en los colindantes."
    partes = []
    for c in cands:
        donde = "" if not c["vecino"] else f", {c['grupo'].replace(' Aurum', '')}"
        partes.append(f"{c['nombre']} ({c['mat']}{donde}, libre {_hhmm(c['hueco'][0])}–{_hhmm(c['hueco'][1])})")
    return "Puede ir: " + " · ".join(partes)
