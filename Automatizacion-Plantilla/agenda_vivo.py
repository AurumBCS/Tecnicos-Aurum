"""
"Cumplimiento de hoy" (vista del JE en la app) desde la consola de Oracle.

1. Lista de las 8:00 (lista_8): los mantenimientos con los que sale cada técnico. La sube
   mac_tarde.py --manana con los CSV que ya descarga para la ruta (type=agenda-hoy), sin
   depender del correo de Verisure (el 12/11 no llegó). agenda_cruce.py la compara después
   con el Excel de Verisure de las 8:00 y, si el Mac no pudo subirla, sube la de Verisure.
2. Estados en vivo (main): la Lambda, cada 20 minutos de 8:10 a 18:50 (L-V; sábado de 8:10 a 14:50), descarga la
   consola y sube el estado de cada mantenimiento de hoy (type=agenda-vivo). La app avisa al JE
   de los que van a quedar fuera de su franja ("en riesgo": Oracle prevé empezarlos después de
   que acabe) o ya lo están ("fuera de franja").

Solo viajan números de mantenimiento, estados, horas y matrículas: ningún dato de clientes.
"""

import csv
import io
import json
import os
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Madrid")
EXEC = ("https://script.google.com/macros/s/AKfycbxotyAfeX08YR-Sx4QuYCt41SOwmfVX5ltxq4n0L2-"
        "XVJoahUkdlo4_EY8-SCDfVgR7/exec")
CLAVE_FICHERO = Path("/Users/gustavoperez/Correo Recuentos/recuentos_clave.txt")
# Copia de la lista de las 8:00 en el Mac, para compararla con el Excel de Verisure (agenda_cruce.py)
FOTO_DIR = Path(os.environ.get("AGENDA_FOTO_DIR")
                or "/Users/gustavoperez/Control Fichajes Tecnicos/agenda-apertura-cierre/oracle_8")
CLAVE_S3_SESION = "sesion_consola.json"
ESTADOS = {"Pendiente": "P", "Iniciado": "I", "Completado": "C", "Suspendido": "S",
           "Cancelado": "X", "No completado": "N"}


def _url():
    return os.environ.get("RECUENTOS_SCRIPT_URL", EXEC).strip()


def _clave():
    return os.environ.get("RECUENTOS_KEY", "").strip() or CLAVE_FICHERO.read_text().strip()


def _post(tipo, datos):
    req = urllib.request.Request(_url() + "?type=" + tipo, data=json.dumps(datos).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        res = json.loads(r.read().decode())
    if not res.get("ok"):
        raise RuntimeError(f"el Apps Script no guardó {tipo}: {res.get('error')}")
    return res


def _filas(csvs):
    for _, texto in csvs:
        for r in csv.DictReader(io.StringIO(texto)):
            n = str(r.get("Número de Mantenimiento") or "").strip()
            if n:
                yield n, r


def cuadrante():
    """{matrícula: fila del cuadrante} (JDE, nombre) desde ?type=recuentos."""
    url = _url() + "?type=recuentos&token=" + os.environ["RECUENTOS_APP_TOKEN"].strip()
    with urllib.request.urlopen(url, timeout=180) as r:
        return {f["Matricula"].strip().upper(): f for f in csv.DictReader(io.StringIO(r.read().decode()))
                if f.get("Matricula")}


def lista_8(csvs, gente):
    """Mantenimientos con técnico y no cancelados: [{mat, tecnico, jde, n, tipo, ts, orden}]."""
    out = []
    for n, r in _filas(csvs):
        mat = str(r.get("Técnico") or "").strip().upper()
        if not mat or r.get("Estado TOA") == "Cancelado":
            continue
        g = gente.get(mat, {})
        out.append({"mat": mat, "n": n, "jde": (g.get("JDE") or "?").strip().upper(),
                    "tecnico": f"{g.get('Nombre(S)', '')} {g.get('Apellidos(S)', '')}".strip(),
                    "tipo": r.get("Tipo de Actividad") or "",
                    "ts": r.get("Timeslot") or r.get("Ventana de Servicio") or "",
                    "orden": r.get("Orden en la Agenda") or ""})
    return out


def subir_lista(dia_iso, lista):
    return _post("agenda-hoy", {"key": _clave(), "dia": dia_iso, "filas": lista})


def guardar_foto(dia_iso, lista):
    """Copia local (sin datos de clientes) para compararla con el Excel de Verisure."""
    if FOTO_DIR.parent.exists():
        FOTO_DIR.mkdir(exist_ok=True)
        (FOTO_DIR / f"{dia_iso}.json").write_text(json.dumps(lista, ensure_ascii=False), encoding="utf-8")


def estados(csvs):
    """{numero: [estado, hora de inicio (prevista si está pendiente), matrícula]}"""
    out = {}
    for n, r in _filas(csvs):
        e = str(r.get("Estado TOA") or "").strip()
        out[n] = [ESTADOS.get(e, "?"), str(r.get("Hora de Inicio") or "").strip()[:5],
                  str(r.get("Técnico") or "").strip().upper()]
    return out


# ── Avisos push (17/11/2026) ─────────────────────────────────────────────────
# Con los estados de cada pasada se deciden los avisos y se mandan a Render (confirmaciones-sms/push.js),
# que los entrega a quien los tenga activados en la app y no repite ninguno en el día:
#  - técnico: mantenimiento Iniciado que tiene sugerencias de RM (las de la ruta, ?type=ruta-sugerencias);
#  - JE: mantenimiento Pendiente de su equipo en riesgo (Oracle prevé empezar después del fin de la franja)
#    o fuera de franja (ya pasó el fin y sigue sin empezar). Mismo criterio que "Cumplimiento de hoy".
# Sin datos de clientes. Si algo falla aquí, el Cumplimiento en vivo sigue igual.
PUSH_URL = os.environ.get("PUSH_URL", "https://tecnicos-aurum.onrender.com/push/avisos")
# Prueba con Gustavo (17/11/2026): los avisos del equipo de 302154 (que lleva él) le llegan también a GD5381
PUSH_COPIAS = {"302154": "GD5381"}


def sugerencias_dia(dia_iso):
    """{numero: {alertas, hacer, nivel, entendido}} de todos los mantenimientos de ese día con sugerencias."""
    url = _url() + "?type=ruta-sugerencias&token=" + os.environ["RECUENTOS_APP_TOKEN"].strip()
    with urllib.request.urlopen(url, timeout=120) as r:
        filas = csv.DictReader(io.StringIO(r.read().decode()))
        return {f["numero"].strip(): {"alertas": f.get("alertas") or "", "hacer": f.get("hacer") or "",
                                      "nivel": (f.get("nivel") or "").strip(), "entendido": (f.get("entendido") or "").strip(),
                                      "actualizado": (f.get("actualizado") or "").strip()}
                for f in filas if f.get("fecha") == dia_iso}


def sugerencias_rm(dia_iso, todas=None):
    """{numero: (alertas, hacer, nivel, entendido, hora en que se subieron hoy o "")} con alertas de RM."""
    todas = sugerencias_dia(dia_iso) if todas is None else todas
    return {n: (d["alertas"], d["hacer"], d["nivel"] or "media", d["entendido"],
                d.get("actualizado", "")[11:16] if d.get("actualizado", "").startswith(dia_iso) else "")
            for n, d in todas.items() if d["alertas"].strip()}


# ── Sugerencias de los mantenimientos que entran durante el día (07/12/2026) ──────────────────
# La ruta del día la lee el Mac la tarde anterior (y a las 8:00 lo nuevo). Lo que entra o se reasigna después
# no tenía sugerencias: en cada pasada, con la misma sesión de Oracle, se leen las fichas de los mantenimientos
# de hoy pendientes o iniciados que aún no se han leído (como mucho MAX_FICHAS_PASADA; el resto, en la siguiente)
# y se añaden (modo "anadir" del Apps Script). Los ya leídos sin sugerencias (montajes sin zonas...) se apuntan en
# S3 para no leerlos cada 20 minutos.
MAX_FICHAS_PASADA = 30
CLAVE_S3_LEIDAS = "sugerencias_leidas.json"


def _leidas(dia_iso, guardar=None):
    from ov_comun import _s3

    cliente, bucket = _s3()
    if not cliente:
        return set()
    try:
        if guardar is not None:
            cliente.put_object(Bucket=bucket, Key=CLAVE_S3_LEIDAS, ServerSideEncryption="AES256",
                               Body=json.dumps({"dia": dia_iso, "numeros": sorted(guardar)}).encode())
            return guardar
        d = json.loads(cliente.get_object(Bucket=bucket, Key=CLAVE_S3_LEIDAS)["Body"].read())
        return set(d.get("numeros") or []) if d.get("dia") == dia_iso else set()
    except Exception as e:  # primera vez del día o sin permiso: se leen otra vez (con el tope por pasada)
        print(f"[vivo] leídos en S3 ({'guardar' if guardar is not None else 'bajar'}): {type(e).__name__}")
        return set()


def sugerencias_nuevas(page, csvs, hoy, ya):
    """Lee las fichas de los mantenimientos de hoy sin sugerencias y las sube. Devuelve los números añadidos."""
    import ofs_rm_prueba
    import rm_sugerencias
    import ruta_sugerencias

    leidas = _leidas(hoy)
    pendientes = []
    for n, r in _filas(csvs):
        e = ESTADOS.get(str(r.get("Estado TOA") or "").strip(), "?")
        tipo = str(r.get("Tipo de Actividad") or "").lower()
        if (e in ("P", "I") and n not in ya and n not in leidas and str(r.get("Técnico") or "").strip()
                and not any(t in tipo for t in rm_sugerencias.TIPOS_SIN_SUGERENCIAS)):
            pendientes.append(n)
    pendientes = list(dict.fromkeys(pendientes))
    if not pendientes:
        return []
    lote = pendientes[:MAX_FICHAS_PASADA]
    print(f"[vivo] sugerencias: {len(pendientes)} mantenimientos de hoy sin leer, se leen {len(lote)}")
    res = ofs_rm_prueba.leer_varias(page, lote, [], [], directo=True, filas_csv=dict(_filas(csvs)))
    filas = {f["numero"]: f for f in ruta_sugerencias._filas_ruta(csvs, hoy)}
    datos = [dict(filas[n], ficha=res[n]) for n in lote if isinstance(res.get(n), dict)]
    sug = ruta_sugerencias.sugerencias(datos)
    if sug:
        ruta_sugerencias.enviar([hoy], sug, anadir=True)
    # Leídos = los que se abrieron (con o sin sugerencias); los que fallaron se intentan en la siguiente pasada
    _leidas(hoy, leidas | {n for n in lote if res.get(n) is not None})
    return [s["numero"] for s in sug]


def _franja(ts):
    import re
    m = re.search(r"(\d{1,2})\D+(\d{1,2})", str(ts or ""))
    return (int(m.group(1)), int(m.group(2))) if m else None


def _min(h):
    import re
    m = re.match(r"^(\d{1,2}):(\d{2})", str(h or ""))
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def _corta(texto, n):
    partes = [p.strip() for p in str(texto or "").split("||") if p.strip()]
    t = "; ".join(partes[:2]) + (f" (+{len(partes) - 2})" if len(partes) > 2 else "")
    return t if len(t) <= n else t[:n - 1] + "…"


def avisos(csvs, gente, sugerencias, ahora):
    """Lista de avisos [{mat, id, titulo, cuerpo}] para esta pasada."""
    out = []
    ahora_min = ahora.hour * 60 + ahora.minute
    # Quién de Aurum tiene hueco para hacerlo, en su bucket o en uno colindante (huecos_vivo.py, 27/11/2026)
    try:
        import huecos_vivo
        rs, tabla = huecos_vivo.rutas(csvs), huecos_vivo.colindantes()
    except Exception as e:
        print(f"[vivo] sugerencias de hueco no disponibles: {type(e).__name__}: {e}")
        rs = None

    def quien(n):
        if rs is None:
            return ""
        try:
            return " " + huecos_vivo.texto(huecos_vivo.candidatos(n, rs, gente, ahora_min, ahora.weekday() == 5, tabla))
        except Exception as e:
            print(f"[vivo] sugerencia de hueco para {n} no calculada: {type(e).__name__}: {e}")
            return ""

    for n, r in _filas(csvs):
        e = ESTADOS.get(str(r.get("Estado TOA") or "").strip(), "?")
        mat = str(r.get("Técnico") or "").strip().upper()
        tipo = str(r.get("Tipo de Actividad") or "").strip()
        ts = str(r.get("Timeslot") or r.get("Ventana de Servicio") or "").strip()
        if not mat:
            continue
        g = gente.get(mat) or {}
        je = str(g.get("JDE") or "").strip().upper()
        nombre = f"{g.get('Nombre(S)', '')} {g.get('Apellidos(S)', '')}".strip() or mat
        copia = PUSH_COPIAS.get(je)
        if e == "I" and n in sugerencias:
            alertas, hacer, nivel, entendido, subida = sugerencias[n]
            cuerpo = _corta(alertas, 140).rstrip(".") + (f". Revisa: {_corta(hacer, 140)}" if hacer.strip() else "")
            if nivel != "alta":
                out.append({"mat": mat, "id": "rm:" + n, "titulo": f"⚠️ Riesgo de RM · {tipo or 'Mto'} {n}", "cuerpo": cuerpo})
                if copia:
                    out.append(dict(out[-1], mat=copia, id="copia-rm:" + n, titulo=f"⚠️ RM · {nombre} · {tipo or 'Mto'} {n}"))
            else:
                # Riesgo ALTO (07/12/2026): aviso insistente (la app abre la pantalla roja con alarma por el ?rmalta=);
                # si a los 20 min de iniciarlo no ha pulsado "Entendido", se repite; a los 40, se avisa a su JE.
                url = f"./?rmalta={n}"
                out.append({"mat": mat, "id": "rm:" + n, "titulo": f"🚨 RIESGO ALTO DE RM · {tipo or 'Mto'} {n}",
                            "cuerpo": cuerpo, "url": url})
                # Se cuenta desde que lo inició o, si las sugerencias se leyeron después (cita nueva), desde entonces
                marcas = [m for m in (_min(str(r.get("Hora de Inicio") or "")[:5]), _min(subida)) if m is not None]
                desde = ahora_min - max(marcas) if marcas else 0
                if not entendido and desde >= 20:
                    out.append({"mat": mat, "id": "rm2:" + n, "url": url, "cuerpo": cuerpo,
                                "titulo": f"🚨 Sin confirmar · RIESGO ALTO · {tipo or 'Mto'} {n}"})
                if not entendido and desde >= 40 and je:
                    out.append({"mat": je, "id": "rmje:" + n, "titulo": f"🚨 {nombre} no ha confirmado un RIESGO ALTO de RM",
                                "cuerpo": f"{tipo or 'Mto'} {n} (iniciado a las {str(r.get('Hora de Inicio'))[:5]}): " + cuerpo})
                if copia:
                    out.append({"mat": copia, "id": "copia-rm:" + n, "cuerpo": cuerpo,
                                "titulo": f"🚨 RM ALTO · {nombre} · {tipo or 'Mto'} {n}"})
        f = _franja(ts)
        if e != "P" or not f or not je:
            continue
        ini = _min(str(r.get("Hora de Inicio") or "")[:5])
        antes = len(out)
        if ahora_min >= f[1] * 60:
            out.append({"mat": je, "id": "fuera:" + n, "titulo": f"🔴 Fuera de franja · {nombre}",
                        "cuerpo": f"{tipo or 'Mto'} {n}, franja {f[0]}-{f[1]}h, sin empezar a las {ahora:%H:%M}." + quien(n)})
        elif ini is not None and ini >= f[1] * 60:
            out.append({"mat": je, "id": "riesgo:" + n, "titulo": f"🟠 En riesgo · {nombre}",
                        "cuerpo": f"{tipo or 'Mto'} {n}, franja {f[0]}-{f[1]}h: Oracle prevé empezar a las {str(r.get('Hora de Inicio'))[:5]}." + quien(n)})
        if copia and len(out) > antes:
            out.append(dict(out[-1], mat=copia, id="copia-" + out[-1]["id"]))
    return out


def _vapid():
    """Clave privada de los avisos, derivada de RECUENTOS_KEY (ver confirmaciones-sms/push.js)."""
    import base64
    import hashlib
    d = hashlib.sha256(("aurum-vapid|" + _clave()).encode()).digest()
    return base64.urlsafe_b64encode(d).decode().rstrip("=")


def enviar_avisos(lista):
    # Se llama aunque no haya avisos: así Render recupera la clave tras un redespliegue y no se duerme
    req = urllib.request.Request(PUSH_URL, data=json.dumps({"key": _clave(), "vapid": _vapid(), "avisos": lista}).encode(),
                                 headers={"Content-Type": "application/json"})
    # Render gratis se duerme: la primera petición puede tardar ~1 min en despertarlo
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.loads(r.read().decode())


def _sesion(ruta, subir=False):
    """Sesión de la consola guardada en S3 (como la de la app OV), para no entrar con Microsoft cada 20 min."""
    from ov_comun import _s3

    cliente, bucket = _s3()
    if not cliente:
        return
    try:
        if subir:
            cliente.upload_file(str(ruta), bucket, CLAVE_S3_SESION, ExtraArgs={"ServerSideEncryption": "AES256"})
        else:
            cliente.download_file(bucket, CLAVE_S3_SESION, str(ruta))
            os.chmod(ruta, 0o600)
    except Exception as e:  # primera vez o sin permiso: se entra con Microsoft
        print(f"[vivo] sesión en S3 ({'subir' if subir else 'bajar'}): {type(e).__name__}")


# ── Hoja de Anna (PETICIONADOR ANNA), 18/11/2026 ─────────────────────────────
# En cada pasada, con los estados ya descargados, se pone el ESTADO de las filas de hoy: Iniciado -> INICIADO,
# Completado -> FINALIZADO, Suspendido/Cancelado/No completado -> SUSPENDIDO. INICIADO se cambia en una pasada
# posterior; lo que haya escrito Anna no se pisa (lo decide el script de la hoja). Las de días anteriores las sigue
# cerrando el barrido de las 8:00 del Mac (huecos/barrido_huecos.py). URL y clave en variables de la Lambda.
ESTADO_HOJA = {"I": "INICIADO", "C": "FINALIZADO", "S": "SUSPENDIDO", "X": "SUSPENDIDO", "N": "SUSPENDIDO"}


def _hoja_anna(datos):
    url, clave = os.environ.get("HUECOS_HOJA_URL", "").strip(), os.environ.get("HUECOS_HOJA_CLAVE", "").strip()
    if not url or not clave:
        return None
    req = urllib.request.Request(url, data=json.dumps(dict(datos, clave=clave)).encode(),
                                 headers={"Content-Type": "text/plain"})
    with urllib.request.urlopen(req, timeout=90) as r:
        res = json.loads(r.read().decode())
    if not res.get("ok"):
        raise RuntimeError(f"hoja de Anna: {res.get('error')}")
    return res


def cambios_hoja(filas, est, hoy):
    """Filas de hoy de la hoja (sin ESTADO o con INICIADO) -> cambios a escribir según el estado en Oracle.
    Solo las de hoy: los estados son los de hoy (y un script de la hoja anterior a esta versión devuelve otras)."""
    cambios = []
    for f in filas:
        if f.get("fecha") != hoy:
            continue
        nuevo = ESTADO_HOJA.get((est.get(str(f.get("mto", "")).strip()) or ["?"])[0])
        if nuevo:
            cambios.append({"hoja": f["hoja"], "fila": f["fila"], "mto": f["mto"], "estado": nuevo})
    return cambios


def estados_a_hoja(est, hoy):
    j = _hoja_anna({"accion": "pendientes", "hoy": True})
    if j is None:
        return "sin configurar (HUECOS_HOJA_URL / HUECOS_HOJA_CLAVE)"
    filas = [f for f in j.get("filas", []) if f.get("fecha") == hoy]
    cambios = cambios_hoja(filas, est, hoy)
    if not cambios:
        return f"{len(filas)} filas de hoy abiertas, ningún cambio"
    r = _hoja_anna({"accion": "estados", "cambios": cambios})
    return (f"{len(filas)} filas de hoy abiertas, {r.get('escritas', 0)} escritas"
            + (f", errores: {'; '.join(r.get('errores', [])[:5])}" if r.get("errores") else ""))


# Producción en puntos (Gustavo, 30/11/2026): A = 1, B = 2,2; solo los Completados. B: montaje/nueva instalación,
# ANP, upgrade/cambio de equipo, ampliación de más de 6 y ampliaciones de 2 o más cámaras Arlo. Lo demás, A
# (desmontaje y ampliación 3 a 6 incluidos). Verisure lo confirma después con la Tipologia de Mtos_Finalizados.
def _es_b(tipo):
    import re
    import unicodedata
    t = unicodedata.normalize("NFD", str(tipo or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    if "desmontaje" in t:
        return False
    if re.search(r"montaje|nueva instalacion|\banp\b|upgrade|cambio de equipo|mas de 6", t):
        return True
    m = re.search(r"(\d+)\s*camaras?", t)
    return bool(m and int(m.group(1)) >= 2)


def _hora_min(h):
    import re
    m = re.match(r"^\s*(\d{1,2}):(\d{2})", str(h or ""))
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


# Gustavo, 01/12/2026: Verisure no cuenta una ampliación del mismo cliente (Número de Instalación) que empieza
# menos de 4 horas después de que acabe otro mantenimiento completado de ese cliente el mismo día (p. ej. montaje
# y ampliación seguidos). Si empieza a las 4 h o más, cuenta normal. El primero cuenta siempre.
SEPARACION_AMPLIACION = 4 * 60


def _ampliacion_seguida(r, completados):
    t = str(r.get("Tipo de Actividad") or "").lower()
    inst = str(r.get("Número de Instalación") or "").strip()
    ini = _hora_min(r.get("Hora de Inicio"))
    if "ampliaci" not in t or not inst or ini is None:
        return False
    for o in completados:
        if o is r or str(o.get("Número de Instalación") or "").strip() != inst:
            continue
        fin = _hora_min(o.get("Hora de Fin"))
        if fin is not None and fin <= ini + 5 and ini - fin < SEPARACION_AMPLIACION \
                and (_hora_min(o.get("Hora de Inicio")) or 0) < ini:
            return True
    return False


def produccion(csvs):
    """{matrícula: [nº A completados, nº B completados]} de hoy, sin las ampliaciones seguidas."""
    completados, vistos = [], set()
    for n, r in _filas(csvs):
        if n in vistos or str(r.get("Estado TOA") or "").strip() != "Completado":
            continue
        vistos.add(n)
        completados.append(r)
    prod, quitadas = {}, 0
    for r in completados:
        mat = str(r.get("Técnico") or "").strip().upper()
        if not mat:
            continue
        if _ampliacion_seguida(r, completados):
            quitadas += 1
            continue
        prod.setdefault(mat, [0, 0])[1 if _es_b(r.get("Tipo de Actividad")) else 0] += 1
    if quitadas:
        print(f"[vivo] producción: {quitadas} ampliaciones seguidas del mismo cliente no cuentan")
    return prod


def main(cierre=False, dia=None):
    """cierre=True (pasada de las 22:00, 03/12/2026): solo recuenta la producción del día, para que cuenten
    los mantenimientos que se cierran después de la última pasada de las 18:50 (338399 cerró el 7.º a las 19:38).
    No sube estados, ni manda avisos, ni toca la hoja de Anna (sí detecta las ventas de los que cerraron tarde, sin aviso). Con dia="AAAA-MM-DD" recalcula ese día (a mano)."""
    from playwright.sync_api import sync_playwright

    import consola_sso
    from comun_ofs import CARPETA_BASE, LAUNCH_ARGS

    ahora = datetime.now(TZ)
    # Sábado (Gustavo, 19/11/2026): también, de 8:10 a 14:50 (el horario más común es de 9 a 14)
    sabado = ahora.weekday() == 5
    if cierre and dia:
        import re
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(dia)):
            raise ValueError(f"dia no valido: {dia}")
    elif cierre:
        if ahora.weekday() == 6 or not (19 <= ahora.hour < 24):
            print(f"[vivo] cierre fuera de horario ({ahora:%a %H:%M}): no se hace nada")
            return
    elif ahora.weekday() == 6 or not (8 <= ahora.hour < (15 if sabado else 19)):
        print(f"[vivo] fuera de horario ({ahora:%a %H:%M}): no se hace nada")
        return
    hoy = str(dia) if (cierre and dia) else ahora.date().isoformat()
    # Entrada nueva en cada pasada y "Cerrar sesión" al acabar (16/11/2026). La sesion guardada en S3 nunca
    # llego a funcionar (sin permiso en el bucket) y Oracle tampoco acepta una sesion copiada a otro navegador:
    # cada pasada abria una sesion nueva y la dejaba abierta, 33 al dia, y Oracle (3 por usuario) echaba a las
    # tareas del Mac a mitad de lectura.
    correo, clave = consola_sso.leer_credenciales_sso()
    avisos_venta = []
    todas_sug = None
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=LAUNCH_ARGS)
        page = None
        try:
            page = browser.new_context(viewport={"width": 1600, "height": 1000}).new_page()
            consola_sso.entrar_a_consola(page, correo, clave)
            csvs = consola_sso.descargar_csv_grupos(page, hoy)
            # Ventas en la codificación de los completados nuevos (03/12/2026), con la misma sesión de Oracle
            try:
                import ventas_vivo
                avisos_venta = ventas_vivo.detectar(page, csvs, hoy, _post, _clave(), _filas, cierre=cierre)
            except Exception as e:
                print(f"[vivo] ventas no detectadas: {type(e).__name__}: {e}")
            # Sugerencias de lo que ha entrado hoy y no las tenía (07/12/2026), con la misma sesión
            if not cierre:
                try:
                    todas_sug = sugerencias_dia(hoy)
                    nuevas = sugerencias_nuevas(page, csvs, hoy, set(todas_sug))
                    if nuevas:
                        print(f"[vivo] sugerencias añadidas: {len(nuevas)}")
                        todas_sug = sugerencias_dia(hoy)
                except Exception as e:
                    print(f"[vivo] sugerencias nuevas no hechas: {type(e).__name__}: {e}")
        finally:
            if page is not None:
                consola_sso.cerrar_sesion(page)
            browser.close()
    est = estados(csvs)
    if len(csvs) >= 10 and not est:
        # Todos los grupos descargados y ninguno con mantenimientos: es festivo (08/12/2026 dio 34 errores así)
        # Cada pasada lo vuelve a comprobar (sin marca para el resto del día): si un día normal Oracle diera la consola
        # vacía por un fallo puntual, la pasada siguiente ya trabaja con normalidad.
        print(f"[vivo] {hoy}: {len(csvs)} grupos y 0 mantenimientos -> festivo, no se hace nada")
        return
    if len(csvs) < 10 or len(est) < (20 if sabado else 100):   # el sábado hay muchos menos
        raise RuntimeError(f"descarga incompleta de la consola: {len(csvs)} grupos, {len(est)} mantenimientos")
    hora = datetime.now(TZ).strftime("%H:%M")
    if cierre:
        prod = produccion(csvs)
        r = _post("produccion-dia", {"key": _clave(), "dia": hoy, "hora": hora, "prod": prod})
        print(f"[vivo] cierre {hoy} {hora}: producción de {r.get('guardados')} técnicos con completados")
        return
    res = _post("agenda-vivo", {"key": _clave(), "dia": hoy, "hora": hora, "estados": est})
    print(f"[vivo] {hoy} {hora}: {res.get('guardados')} estados subidos")
    try:
        prod = produccion(csvs)
        r = _post("produccion-dia", {"key": _clave(), "dia": hoy, "hora": hora, "prod": prod})
        print(f"[vivo] producción: {r.get('guardados')} técnicos con completados")
    except Exception as e:
        print(f"[vivo] producción no subida: {type(e).__name__}: {e}")
    try:
        lista = avisos(csvs, cuadrante(), sugerencias_rm(hoy, todas_sug), ahora) + avisos_venta
        r = enviar_avisos(lista)
        print(f"[vivo] avisos: {len(lista)} posibles; {r.get('entregados', 0)} entregados, "
              f"{r.get('repetidos', 0)} ya avisados, {r.get('sinAparato', 0)} sin avisos activados"
              + (f" ({r.get('error')})" if r.get("error") else ""))
    except Exception as e:
        print(f"[vivo] avisos no enviados: {type(e).__name__}: {e}")
    try:
        print(f"[vivo] hoja de Anna: {estados_a_hoja(est, hoy)}")
    except Exception as e:
        print(f"[vivo] hoja de Anna no actualizada: {type(e).__name__}: {e}")
    # Si a las 8:00 el Mac no pudo subir la lista, la sube la primera pasada de la mañana
    if not res.get("lista_hoy") and ahora.hour < 9:
        lista = lista_8(csvs, cuadrante())
        subir_lista(hoy, lista)
        print(f"[vivo] la lista de hoy no estaba: subida desde Oracle ({len(lista)} mantenimientos)")
    # Cruce de los correos de agenda a la apertura y al cierre (pestaña "Agenda 8:00"; antes en el Mac a las 8:00).
    # Verisure los manda a las 7:58: se hace en la primera pasada en que estén, hasta las 12:00, una vez al día.
    if ahora.hour < 12:
        try:
            import agenda_cruce
            if agenda_cruce.subido_hoy():
                print("[vivo] cruce de agenda: ya subido hoy")
            elif agenda_cruce.main([], solo_con_hoy=True):
                print("[vivo] cruce de agenda subido")
        except Exception as e:
            print(f"[vivo] cruce de agenda no hecho: {type(e).__name__}: {e}")
            if ahora.hour == 11 and ahora.minute >= 40:   # última pasada de la mañana
                from comun_ofs import enviar_aviso
                enviar_aviso("⚠️ Cruce de agenda de hoy sin hacer",
                             f"La pestaña «Agenda 8:00» no se ha actualizado hoy: {type(e).__name__}: {e}")
