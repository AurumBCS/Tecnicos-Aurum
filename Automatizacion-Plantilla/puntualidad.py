"""
Puntualidad (Gustavo, 15/12/2026): a qué hora ponen los técnicos el mantenimiento en pruebas.

Cada mañana, después de la ruta de las 8:00 (tarde_mac.sh --manana), descarga de la consola de Oracle las
actividades del día laborable anterior (la misma descarga que agenda_vivo: técnico, "Hora de Inicio" e "Inicio
Puesta en Pruebas" de cada mantenimiento) y sube una fila por mantenimiento iniciado a la pestaña "Puntualidad"
de la hoja de RM (Apps Script type=puntualidad). La app lo enseña en la pestaña "Puntualidad" de la vista de
coordinador (GD5381, CM9651, Blas, JR9426 y JN4767).

La descarga trae la ÚLTIMA puesta en pruebas (si la quitan y la vuelven a poner, la segunda). Por eso, a los que
salen fuera de tiempo se les lee además el "Histórico" de la ficha, que tiene la primera (307113 el 14/12: 09:48
en el Histórico, 09:51 en la descarga). Hasta el 15/12 la lista salía de la ruta de las 8:00 y se perdían los
mantenimientos que entraban después (el de las 9:04 de 307113 ese día).

Reglas (Gustavo, 15/12/2026):
  - Primera puesta en pruebas del día: antes de las 9:15 si la primera cita prevista era a las 9:00 (o antes).
    Si la primera cita era más tarde, no cuenta como llegada tarde.
  - Resto de mantenimientos: en pruebas como mucho 10 minutos después de pulsar "Iniciar".
Canarias: "Hora de Inicio" viene en hora de allí y la puesta en pruebas en hora peninsular (una hora más):
aquí se pasa todo a la hora del técnico.

Solo horas, matrículas y números de mantenimiento; nada del cliente.

  python3 puntualidad.py                -> días laborables pendientes (hasta 3 días atrás)
  python3 puntualidad.py 2026-12-14     -> ese día si no está subido (--forzar: aunque lo esté)
  --hasta HH:MM: para a esa hora y guarda el avance; --subir: solo sube lo ya calculado
"""

import json
import os
import re
import sys
import urllib.parse
import urllib.request
import csv
import io
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

CARPETA = Path(os.environ.get("PUNTUALIDAD_DIR") or Path.home() / "Correo Recuentos" / "puntualidad")
CANARIAS = ("Tenerife", "Canaria", "Palmas", "Lanzarote", "Fuerteventura", "La Palma")
LIMITE_PRIMERA = "09:15"
LIMITE_MIN = 10
MAX_HISTORICOS = 1500    # Históricos por ejecución (unos 70-80 min con 3 pestañas); lo que sobre, al día siguiente
COLS = ["dia", "mat", "tecnico", "jde", "jefe", "grupo", "n", "previsto", "ini", "pru", "min", "primera",
        "cita_dia", "fuera", "retrasado"]


def _hechos():
    f = CARPETA / "hechos.json"
    return set(json.loads(f.read_text())) if f.exists() else set()


def _marcar_hecho(dia):
    h = _hechos() | {dia}
    (CARPETA / "hechos.json").write_text(json.dumps(sorted(h)[-60:]))


def dias_pendientes(hoy):
    """Días laborables (L-S) de los 3 anteriores a hoy que aún no se han subido."""
    hechos, dias = _hechos(), []
    for k in (3, 2, 1):
        d = hoy - timedelta(days=k)
        if d.weekday() != 6 and d.isoformat() not in hechos:
            dias.append(d.isoformat())
    return dias


def _hora(v):
    """"09 - 10" / "12:00 - 13:55" / "09:04" -> "09:00" / "12:00" / "09:04"."""
    m = re.match(r"\s*(\d{1,2})(?::(\d{2}))?", str(v or ""))
    return f"{int(m.group(1)):02d}:{m.group(2) or '00'}" if m else ""


def _min(hm):
    return int(hm[:2]) * 60 + int(hm[3:5])


def actividades(csvs, dia):
    """[{n, mat, grupo, previsto, ini, pru}] de la descarga de la consola de ese día (consola_sso.descargar_csv_grupos).
    pru en hora peninsular, tal cual; sin canceladas ni pendientes."""
    out = []
    for grupo, texto in csvs:
        for r in csv.DictReader(io.StringIO(texto)):
            n = str(r.get("Número de Mantenimiento") or "").strip()
            mat = str(r.get("Técnico") or "").strip().upper()
            if not n.isdigit() or not mat or r.get("Estado TOA") in ("Cancelado", "Pendiente"):
                continue
            pru = str(r.get("Inicio Puesta en Pruebas") or "").strip()
            ini = _hora(r.get("Hora de Inicio"))
            # Sin franja (los que se crean en el día para sustituir a otro, como el de las 9:04 de 307113 el 14/12,
            # que sustituía a uno de 9 a 10 cancelado): la hora en punto en la que lo empezó
            previsto = _hora(r.get("Ventana de Servicio") or r.get("Timeslot")) or (ini[:2] + ":00" if ini else "")
            out.append({"n": n, "mat": mat, "grupo": grupo, "ini": ini, "previsto": previsto,
                        "pru": pru[11:16] if pru.startswith(dia) else ""})
    return out


def _url():
    return os.environ.get("RECUENTOS_SCRIPT_URL", "").strip() or \
        "https://script.google.com/macros/s/AKfycbxotyAfeX08YR-Sx4QuYCt41SOwmfVX5ltxq4n0L2-XVJoahUkdlo4_EY8-SCDfVgR7/exec"


def plantilla():
    """{matricula: (nombre, jde, nombre del jde)} del Cuadrante (type=recuentos, como la Agenda 8:00)."""
    import agenda_cruce
    url = _url() + "?" + urllib.parse.urlencode({"token": agenda_cruce.app_token(), "type": "recuentos"})
    gente = {x["Matricula"]: x for x in csv.DictReader(io.StringIO(urllib.request.urlopen(url, timeout=180).read().decode()))}
    nombre = lambda m: f"{gente[m]['Nombre(S)']} {gente[m]['Apellidos(S)']}".strip() if m in gente else ""
    return {m: (nombre(m), g.get("JDE", ""), nombre(g.get("JDE", ""))) for m, g in gente.items()}


def _hm(dt):
    return dt.strftime("%H:%M")


def calcular(dia, acts, hist, gente):
    """Filas para la hoja (una por mantenimiento iniciado ese día). hist: {n: Histórico} de los que se hayan leído
    (de ahí la PRIMERA puesta en pruebas y el "Iniciar" de justo antes; si no, lo de la descarga)."""
    filas, por_tec, previstos = [], {}, {}
    for a in acts:
        if a["previsto"]:
            previstos[a["mat"]] = min(previstos.get(a["mat"], "99:99"), a["previsto"])
    dd = datetime.strptime(dia, "%Y-%m-%d").strftime("%d/%m/%y")
    for a in acts:
        if not a["ini"]:
            continue
        ini, pru, ret, h = a["ini"], a["pru"], 0, hist.get(a["n"])
        if h:
            prus = sorted(x[11:16] for x, _ in h["pru"] if x.startswith(dia))
            if prus:
                pru = min(pru or "99:99", prus[0])
            ret = 1 if any(x.startswith(dd) for x in h["ret"]) else 0
        if pru and any(k in a["grupo"] for k in CANARIAS):
            m = _min(pru) - 60
            pru = f"{m // 60:02d}:{m % 60:02d}"
        if h and pru:
            antes = sorted(x[9:14] for x in h["ini"] if x.startswith(dd) and x[9:14] <= pru)
            if antes:
                ini = antes[-1]
        fila = {"dia": dia, "mat": a["mat"], "grupo": a["grupo"].replace(" Aurum", ""), "n": a["n"],
                "previsto": a["previsto"], "ini": ini, "pru": pru, "min": max(0, _min(pru) - _min(ini)) if pru else "",
                "primera": 0, "cita_dia": previstos.get(a["mat"], ""), "fuera": 0, "retrasado": ret}
        nombre, jde, jefe = gente.get(a["mat"], ("", "", ""))
        fila.update(tecnico=nombre, jde=jde, jefe=jefe)
        filas.append(fila)
        por_tec.setdefault(a["mat"], []).append(fila)
    for tec, l in por_tec.items():
        con = sorted((x for x in l if x["pru"]), key=lambda x: x["pru"])
        if con:
            p = con[0]
            p["primera"] = 1
            p["fuera"] = 1 if p["pru"] > LIMITE_PRIMERA and (p["cita_dia"] or "99:99") <= LIMITE_PRIMERA else 0
        for x in con[1:]:
            x["fuera"] = 1 if x["min"] > LIMITE_MIN else 0
    return filas


def subir(dias, filas):
    import agenda_vivo
    datos = {"key": agenda_vivo._clave(), "dias": dias, "filas": [[str(f.get(c, "")) for c in COLS] for f in filas]}
    req = urllib.request.Request(_url() + "?type=puntualidad", data=json.dumps(datos).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        res = json.loads(r.read().decode())
    if not res.get("ok"):
        raise RuntimeError(res.get("error") or "respuesta sin ok")
    return res


class _Hora(Exception):
    pass


def _parcial(dia):
    f = CARPETA / f"parcial_{dia}.json"
    ya = json.loads(f.read_text()) if f.exists() else {}
    # Los Históricos vacíos (no había cargado la pantalla, antes del 15/12) se vuelven a leer
    return {n: h for n, h in ya.items() if h.get("pasos", 1) and (h.get("ini") or h.get("pru") or h.get("ter"))}


def _subir_guardados(rc=0):
    """Sube los días calculados que aún no están en la app (p. ej. si falló la subida)."""
    hechos = _hechos()
    for f in sorted(CARPETA.glob("20??-??-??.json")):
        d = f.stem
        if d in hechos:
            continue
        filas = json.loads(f.read_text())
        try:
            r = subir([d], filas)
            _marcar_hecho(d)
            print(f"[punt] {d}: subidas {r.get('guardadas')} filas ({sum(x['fuera'] for x in filas)} fuera de tiempo)", flush=True)
        except Exception as e:
            print(f"[punt] {d}: no se pudo subir ({e}); se reintenta en la siguiente", flush=True)
            rc = 1
    return rc


def main(argv=None):
    """Argumentos: días AAAA-MM-DD (si no, los pendientes), --hasta HH:MM (para antes de esa hora y guarda
    el avance: la siguiente ejecución sigue donde lo dejó), --subir (solo sube lo ya calculado)."""
    argv = sys.argv[1:] if argv is None else argv
    CARPETA.mkdir(parents=True, exist_ok=True)
    if "--subir" in argv:
        return _subir_guardados()
    from playwright.sync_api import sync_playwright
    import chrome_compartido
    import consola_sso
    import mac_tarde
    import ofs_rm_prueba
    from comun_ofs import registrar_error

    tz = ZoneInfo("Europe/Madrid")
    hoy = datetime.now(tz).date()
    hasta = argv[argv.index("--hasta") + 1] if "--hasta" in argv else ""
    dias = [a for a in argv if re.fullmatch(r"\d{4}-\d{2}-\d{2}", a)]
    if dias and "--forzar" not in argv:
        dias = [d for d in dias if d not in _hechos()]     # los ya subidos no se repiten (--forzar sí)
    dias = dias or ([] if any(re.fullmatch(r"\d{4}-\d{2}-\d{2}", a) for a in argv) else dias_pendientes(hoy))
    if not dias:
        print("[punt] nada pendiente", flush=True)
        return _subir_guardados()

    gente = plantilla()
    inicio = datetime.now()
    correo, clave = consola_sso.leer_credenciales_sso()
    rc = 0
    with sync_playwright() as p:
        browser = chrome_compartido.lanzar(p)
        page = None
        try:
            ctx, page, _ = mac_tarde._entrar(browser, correo, clave)
            # 1) Descargas de la consola (necesitan la pantalla de Actividades: todas antes de abrir fichas)
            trabajo = []
            for d in dias:
                csvs = consola_sso.descargar_csv_grupos(page, d)
                acts = actividades(csvs, d)
                if len(csvs) >= 10 and not acts:
                    print(f"[punt] {d}: sin mantenimientos (festivo)", flush=True)
                    _marcar_hecho(d)
                elif len(csvs) < 10:
                    print(f"[punt] {d}: solo {len(csvs)} grupos descargados; se repite otro día", flush=True)
                    registrar_error("puntualidad", f"{d}: solo {len(csvs)} grupos descargados")
                    rc = 1
                else:
                    trabajo.append((d, acts))
            # 2) Histórico de los que salen fuera de tiempo (la descarga trae la última puesta en pruebas)
            leidos = 0
            for d, acts in trabajo:
                ya = _parcial(d)
                dudosos = [f["n"] for f in calcular(d, acts, ya, gente) if f["fuera"] and f["n"] not in ya]
                if dudosos and leidos + len(dudosos) > MAX_HISTORICOS and leidos:
                    print(f"[punt] {d}: queda para la siguiente ejecución (tope de {MAX_HISTORICOS} Históricos)", flush=True)
                    continue
                print(f"[punt] {d}: {len(acts)} mantenimientos, {len(dudosos)} Históricos por leer", flush=True)

                def guardar(res, d=d, ya=ya):
                    for n, f in res.items():
                        if isinstance(f, dict) and f.get("historial_actividad"):
                            ya[n] = f["historial_actividad"]
                    (CARPETA / f"parcial_{d}.json").write_text(json.dumps(ya))
                    if hasta and datetime.now(tz).strftime("%H:%M") >= hasta:
                        raise _Hora()

                errores = []
                if dudosos:
                    guardar(ofs_rm_prueba.leer_varias(page, dudosos, [], errores, cada=guardar, historico=True))
                    leidos += len(dudosos)
                sin = [n for n in dudosos if n not in ya]
                if len(sin) > max(10, len(dudosos) * 0.3):
                    print(f"[punt] {d}: {len(sin)} de {len(dudosos)} Históricos sin leer; no se guarda, se repite", flush=True)
                    registrar_error("puntualidad", f"{d}: {len(sin)}/{len(dudosos)} Históricos sin leer")
                    rc = 1
                    continue
                filas = calcular(d, acts, ya, gente)
                (CARPETA / f"{d}.json").write_text(json.dumps(filas, ensure_ascii=False))
                (CARPETA / f"parcial_{d}.json").unlink(missing_ok=True)
                print(f"[punt] {d}: {len(filas)} iniciados, {len(dudosos) - len(sin)} Históricos leídos, "
                      f"{sum(f['fuera'] for f in filas)} fuera de tiempo", flush=True)
        except _Hora:
            print(f"[punt] son las {hasta}: paro y guardo el avance", flush=True)
        except Exception as e:
            print(f"[punt] fallo: {e}", flush=True)
            registrar_error("puntualidad", f"lectura: {e}")
            rc = 1
        finally:
            if page is not None and not getattr(browser, "compartido", False):
                try:
                    consola_sso.cerrar_sesion(page)
                except Exception:
                    pass
            try:
                consola_sso.volver_a_actividades(page)
            except Exception:
                pass
            browser.close()
    rc = _subir_guardados(rc)
    print(f"[punt] fin en {round((datetime.now() - inicio).total_seconds() / 60)} min", flush=True)
    return rc


if __name__ == "__main__":
    sys.exit(main())
