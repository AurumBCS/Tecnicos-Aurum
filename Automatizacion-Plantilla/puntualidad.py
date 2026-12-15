"""
Puntualidad (Gustavo, 15/12/2026): a qué hora ponen los técnicos el mantenimiento en pruebas.

Cada mañana, después de la ruta de las 8:00 (tarde_mac.sh --manana), lee en Oracle el "Histórico" de cada
mantenimiento del día laborable anterior (la lista sale de la ruta guardada en RUTA_SUGERENCIAS_DIR) y sube
una fila por mantenimiento iniciado a la pestaña "Puntualidad" de la hoja de RM (Apps Script type=puntualidad).
La app lo enseña en la pestaña "Puntualidad" de la vista de coordinador (GD5381, CM9651 y Blas).

Reglas (Gustavo, 15/12/2026):
  - Primera puesta en pruebas del día: antes de las 9:15 si la primera cita prevista era a las 9:00 (o antes).
    Si la primera cita era más tarde, no cuenta como llegada tarde.
  - Resto de mantenimientos: en pruebas como mucho 10 minutos después de pulsar "Iniciar".
Canarias: el Histórico da "Iniciado" en hora de allí y la puesta en pruebas en hora peninsular (una hora más):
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
RUTA_DIR = Path(os.environ.get("RUTA_SUGERENCIAS_DIR") or Path.home() / "Correo Recuentos" / "ruta_sugerencias")
CANARIAS = ("Tenerife", "Canaria", "Palmas", "Lanzarote", "Fuerteventura", "La Palma")
LIMITE_PRIMERA = "09:15"
LIMITE_MIN = 10
MAX_MTOS = 1500          # por ejecución (unos 70-80 min con 3 pestañas); lo que sobre, al día siguiente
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


def mtos_del_dia(dia):
    """[(numero, tecnico, grupo, previsto)] de la ruta guardada de ese día: la de las 8:00 de ese día si está
    (ruta_<dia>_manana.json) o, si no (sábados), la última de la tarde anterior que lo incluya."""
    candidatos = [RUTA_DIR / f"ruta_{dia}_manana.json"]
    candidatos += sorted(RUTA_DIR.glob(f"ruta_*{dia}*_todos.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for f in candidatos:
        if not f.exists():
            continue
        lista = []
        for x in json.loads(f.read_text()):
            if x.get("fecha") == dia and str(x.get("numero", "")).isdigit():
                lista.append((str(x["numero"]), str(x.get("tecnico", "")), x.get("grupo", ""),
                              ((x.get("ficha") or {}).get("inicio_fin") or "")[:5]))
        if lista:
            print(f"[punt] {dia}: {len(lista)} mantenimientos de {f.name}", flush=True)
            return lista
    print(f"[punt] {dia}: no hay ruta guardada de ese día", flush=True)
    return []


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


def calcular(dia, items, fichas, gente):
    """Filas para la hoja (una por mantenimiento iniciado ese día)."""
    filas, por_tec = [], {}
    previstos = {}
    for n, tec, grupo, previsto in items:
        if previsto:
            previstos[tec] = min(previstos.get(tec, "99:99"), previsto)
    for n, tec, grupo, previsto in items:
        f = fichas.get(n)
        h = f.get("historial_actividad") if isinstance(f, dict) else None
        if not h:
            continue
        canarias = any(k in grupo for k in CANARIAS)
        ini = sorted(datetime.strptime(x, "%d/%m/%y %H:%M") for x in h["ini"])
        ini = [x for x in ini if x.date().isoformat() == dia]
        if not ini:
            continue
        pru = sorted(datetime.strptime(x, "%Y-%m-%d %H:%M") - (timedelta(hours=1) if canarias else timedelta())
                     for x, _ in h["pru"] if x.startswith(dia))
        fila = {"dia": dia, "mat": tec, "grupo": grupo.replace(" Aurum", ""), "n": n, "previsto": previsto,
                "ini": _hm(ini[0]), "pru": "", "min": "", "primera": 0, "cita_dia": previstos.get(tec, ""),
                "fuera": 0, "retrasado": 1 if any(x.startswith(datetime.strptime(dia, "%Y-%m-%d").strftime("%d/%m/%y"))
                                                  for x in h["ret"]) else 0}
        if pru:
            p = pru[0]
            antes = [x for x in ini if x <= p]
            i = antes[-1] if antes else ini[0]
            fila.update(ini=_hm(i), pru=_hm(p), min=max(0, round((p - i).total_seconds() / 60)))
        nombre, jde, jefe = gente.get(tec, ("", "", ""))
        fila.update(tecnico=nombre, jde=jde, jefe=jefe)
        filas.append(fila)
        por_tec.setdefault(tec, []).append(fila)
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
    return json.loads(f.read_text()) if f.exists() else {}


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
    trabajo, total = [], 0
    for d in dias:
        items = mtos_del_dia(d)
        if not items:
            _marcar_hecho(d)     # sin ruta guardada (p. ej. festivo): no se reintenta
            continue
        if trabajo and total + len(items) > MAX_MTOS and not argv:
            print(f"[punt] {d} queda para mañana (tope de {MAX_MTOS} fichas)", flush=True)
            break
        trabajo.append((d, items))
        total += len(items)
    if not trabajo:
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
            for d, items in trabajo:
                ya = _parcial(d)
                fichas = {n: {"historial_actividad": h} for n, h in ya.items()}
                falta = [n for n, *_ in items if n not in ya]
                print(f"[punt] {d}: {len(items)} mantenimientos, {len(ya)} ya leídos, {len(falta)} por leer", flush=True)

                def guardar(res, d=d, ya=ya):
                    for n, f in res.items():
                        if isinstance(f, dict) and f.get("historial_actividad"):
                            ya[n] = f["historial_actividad"]
                    (CARPETA / f"parcial_{d}.json").write_text(json.dumps(ya))
                    if hasta and datetime.now(tz).strftime("%H:%M") >= hasta:
                        raise _Hora()

                errores = []
                if falta:
                    res = ofs_rm_prueba.leer_varias(page, falta, [], errores, cada=guardar, historico=True)
                    fichas.update({n: f for n, f in res.items() if isinstance(f, dict)})
                leidas = sum(1 for n, *_ in items if isinstance(fichas.get(n), dict))
                filas = calcular(d, items, fichas, gente)
                if leidas < len(items) * 0.7:
                    print(f"[punt] {d}: solo {leidas}/{len(items)} fichas leídas; no se guarda, se repite", flush=True)
                    registrar_error("puntualidad", f"{d}: solo {leidas}/{len(items)} fichas leídas")
                    rc = 1
                    continue
                (CARPETA / f"{d}.json").write_text(json.dumps(filas, ensure_ascii=False))
                (CARPETA / f"parcial_{d}.json").unlink(missing_ok=True)
                print(f"[punt] {d}: {leidas}/{len(items)} fichas, {len(filas)} iniciados, "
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
