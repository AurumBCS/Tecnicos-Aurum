"""
Analisis automatico de los mantenimientos repetidos (RM) de un mes, para el
dashboard de RM de la app.

Mes vencido: el RM de un mes son los mantenimientos del mes anterior (el
Excel "Repeated Maintenance Aurum" que llega en octubre trae septiembre y es
el RM de octubre). El Apps Script guarda cada Excel en su pestana "RM <Mes>"
(ver apps-script/RM_mensual.gs).

Que hace:
  1. Pide al Apps Script las RM del mes (type=rm&mes=) y el analisis que ya
     hay (type=rm-analisis&mes=). Solo trabaja las RM que faltan.
  2. Entra en la consola de Oracle (una aprobacion en Authenticator) y lee la
     ficha del mantenimiento ORIGINAL de cada RM (ofs_rm_prueba).
  3. Aplica las reglas de rm_reglas.py y manda el resultado al Apps Script
     (POST type=rm-analisis) cada pocas RM, para no perder nada si se corta.
  4. Si se acaba el tiempo de la Lambda y quedan RM, se vuelve a lanzar a si
     misma (ronda+1). La sesion de Oracle se guarda en /tmp entre rondas: si
     la siguiente ronda cae en el mismo contenedor, no pide otra aprobacion.

No se guardan datos del cliente: solo observaciones del tecnico (ya limpias
de nombres/telefonos/emails por ficha_ofs), codificaciones y el veredicto.

Evento:
  {"tarea": "rm_analizar"}                         -> RM del mes en curso
  {"tarea": "rm_analizar", "mes": "Septiembre"}
  {"tarea": "rm_analizar", "mes": "Septiembre", "tecnicos": ["302154"]}
  {"tarea": "rm_analizar", "max": 20}               -> como mucho 20 RM (prueba)
Variables de entorno: RECUENTOS_SCRIPT_URL, RECUENTOS_APP_TOKEN, RECUENTOS_KEY
(las mismas del control de recuentos) y las de la consola (ETADIRECT_PASS...).
"""

import csv
import io
import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

import rm_reglas
from comun_ofs import CARPETA_BASE, LAUNCH_ARGS, enviar_aviso, registrar_error

MESES = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto",
         "Septiembre", "Octubre", "Noviembre", "Diciembre"]
SESION = Path(CARPETA_BASE) / "ofs_sesion_rm.json"
LOTE = 10                 # RM por cada envio al Apps Script
MARGEN_MS = 150_000       # tiempo que se deja libre al final de la Lambda
MAX_RONDAS = 60


def _entorno(nombre):
    v = os.environ.get(nombre, "").strip()
    if not v:
        raise RuntimeError(f"Falta la variable {nombre} en la Lambda")
    return v


def _get_csv(tipo, mes):
    url = _entorno("RECUENTOS_SCRIPT_URL") + "?" + urllib.parse.urlencode(
        {"type": tipo, "mes": mes, "token": _entorno("RECUENTOS_APP_TOKEN")})
    with urllib.request.urlopen(url, timeout=120) as r:
        return list(csv.DictReader(io.StringIO(r.read().decode("utf-8"))))


def _enviar(filas):
    if not filas:
        return
    datos = {"key": _entorno("RECUENTOS_KEY"), "filas": filas}
    req = urllib.request.Request(_entorno("RECUENTOS_SCRIPT_URL") + "?type=rm-analisis",
                                 data=json.dumps(datos).encode(), headers={"Content-Type": "application/json"})
    # Si a la vez escribe otra tarea (agenda_vivo, cada 20 min), el Apps Script no consigue el bloqueo
    # en 20 s y Google devuelve una página de error en vez de JSON (16/12 18:34): esperar y reintentar.
    for intento in range(1, 5):
        with urllib.request.urlopen(req, timeout=120) as r:
            texto = r.read().decode()
        try:
            res = json.loads(texto)
            break
        except ValueError:
            if intento == 4:
                raise RuntimeError("El Apps Script no devolvio JSON al guardar el analisis: " + texto[:200])
            print(f"[rm] el Apps Script no respondio bien (intento {intento}): se reintenta en {30 * intento} s")
            time.sleep(30 * intento)
    if not res.get("ok"):
        raise RuntimeError("El Apps Script no guardo el analisis: " + str(res.get("error")))
    print(f"[rm] guardadas {res.get('nuevas')} nuevas / {res.get('actualizadas')} actualizadas")


def pendientes(mes, tecnicos=None):
    """RM del mes (repetidas) que todavia no tienen analisis."""
    # Sin pestaña "RM <mes>" (aun no ha llegado su Excel) type=rm devuelve el ultimo Excel, que es de otro mes
    url = _entorno("RECUENTOS_SCRIPT_URL") + "?" + urllib.parse.urlencode(
        {"type": "rm-meses", "token": _entorno("RECUENTOS_APP_TOKEN")})
    with urllib.request.urlopen(url, timeout=120) as r:
        if mes not in r.read().decode("utf-8").strip().split(","):
            return []
    rm = _get_csv("rm", mes)
    hechas = {f.get("nMant", "").strip() for f in _get_csv("rm-analisis", mes)}
    tecs = {t.strip().upper() for t in (tecnicos or []) if t}
    out = []
    for f in rm:
        if f.get("repetido", "").strip().upper() not in ("SI", "SÍ", "1", "TRUE"):
            continue
        n = f.get("nMant", "").strip()
        if not n or n in hechas or (tecs and f.get("tecnico", "").strip().upper() not in tecs):
            continue
        out.append({"nMant": n, "tecnico": f.get("tecnico", "").strip().upper(), "nMantPost": f.get("nMantPost", "").strip(),
                    "motivo": f.get("motivo", "").strip(), "motivoPost": f.get("motivo_post", "").strip()})
    return out


def _fila(mes, rm, ficha):
    if not isinstance(ficha, dict):
        return dict(rm, mes=mes, panel="", severidad="", causas="",
                    queHizo="No se pudo leer la ficha en Oracle.", queFalto="", codificacion="")
    a = rm_reglas.analizar(ficha, rm["motivoPost"])
    return dict(rm, mes=mes, panel=a["panel"], severidad=a["severidad"], causas=";".join(a["causas"]),
                queHizo=a["queHizo"], queFalto=a["queFalto"], codificacion=a["codificacion"])


def _mes_actual():
    return MESES[datetime.now(ZoneInfo("Europe/Madrid")).month - 1]


def _analizar_lista(page, ctx, correo, clave, mes, lista, queda_tiempo, errores, capturas, local=False):
    """Lee la ficha de cada RM con la consola ya abierta y manda el analisis cada LOTE. Devuelve cuantas hizo."""
    import consola_sso
    import ofs_rm_prueba

    hechas, lote, fallos_seguidos = 0, [], 0
    try:
        for i, rm in enumerate(lista, 1):
            if not queda_tiempo():
                break
            ficha = ofs_rm_prueba._leer(page, rm["nMant"], capturas, errores)
            # Varias fichas seguidas sin poder leer = la sesion de Oracle caduco:
            # volver a entrar (pedira otra aprobacion) y reintentar esta RM.
            fallos_seguidos = fallos_seguidos + 1 if ficha is None else 0
            if fallos_seguidos >= 5:
                print("[rm] 5 fichas seguidas sin leer: se vuelve a entrar en la consola")
                page.reload(wait_until="domcontentloaded")
                consola_sso.entrar_a_consola(page, correo, clave)
                ctx.storage_state(path=str(SESION))
                fallos_seguidos = 0
                ficha = ofs_rm_prueba._leer(page, rm["nMant"], capturas, errores)
            lote.append(_fila(mes, rm, ficha))
            hechas += 1
            if local and i % 25 == 0:
                print(f"[rm] {i}/{len(lista)} analizadas")
            if len(lote) >= LOTE:
                _enviar(lote)
                lote = []
    finally:
        try:
            _enviar(lote)
        except Exception as e:
            errores.append(f"envio final: {e}")
    return hechas


def _seguir_en_otra_ronda(context, event, mes, ronda):
    import boto3
    boto3.client("lambda").invoke(FunctionName=context.function_name, InvocationType="Event",
                                  Payload=json.dumps(dict(event, tarea="rm_analizar", mes=mes, ronda=ronda + 1)).encode())
    print("[rm] lanzada la ronda", ronda + 1)


def tras_ruta(context=None):
    """Para descargar_ruta_y_subir.main(despues=...): la tarde de martes y jueves, con la consola que
    ya abrio la descarga de la ruta, analiza las RM nuevas del mes (las del Excel que llega esos dias).
    Si el correo aun no ha llegado no hay pendientes y no hace nada. Un fallo aqui no toca la ruta."""
    def despues(page, ctx, correo, clave):
        try:
            mes = _mes_actual()
            lista = pendientes(mes)
            print(f"[rm] tras la ruta: {len(lista)} RM de {mes} sin analizar")
            if not lista:
                return
            def queda_tiempo():
                return context is None or context.get_remaining_time_in_millis() > MARGEN_MS
            errores, capturas = [], []
            hechas = _analizar_lista(page, ctx, correo, clave, mes, lista, queda_tiempo, errores, capturas)
            ctx.storage_state(path=str(SESION))
            quedan = len(lista) - hechas
            print(f"[rm] tras la ruta: {hechas} analizadas, quedan {quedan}")
            if quedan and context is not None and hechas > 0:
                _seguir_en_otra_ronda(context, {}, mes, 1)
            elif errores:
                enviar_aviso(f"⚠️ Análisis de RM {mes} (tras la ruta): {hechas} analizadas",
                             "\n".join(["Errores:"] + errores), capturas=capturas)
        except Exception as e:
            registrar_error("rm_analizar", f"tras la ruta: {e}")
            enviar_aviso("⚠️ Análisis de RM no hecho tras la ruta", str(e))
    return despues


def main(event=None, context=None):
    import consola_sso

    event = dict(event or {})
    mes = event.get("mes") or _mes_actual()
    ronda = int(event.get("ronda") or 1)
    lista = pendientes(mes, event.get("tecnicos"))
    if event.get("max"):
        lista = lista[: int(event["max"])]
    print(f"[rm] {mes}: {len(lista)} RM pendientes de analizar (ronda {ronda})")
    if not lista:
        return {"mes": mes, "analizadas": 0, "pendientes": 0}

    def queda_tiempo():
        return context is None or context.get_remaining_time_in_millis() > MARGEN_MS

    correo, clave = consola_sso.leer_credenciales_sso()
    hechas, errores, capturas = 0, [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=LAUNCH_ARGS)
        # Cada ronda entra desde cero (sin la sesion guardada de la anterior: Oracle no la acepta en otro
        # navegador) y cierra sesion al acabar. El 22/12/2026 seis rondas sin cerrar dejaron Oracle sin
        # responder en la septima (limite de 3 sesiones por usuario).
        ctx = browser.new_context(viewport={"width": 1600, "height": 1000})
        page = ctx.new_page()
        try:
            consola_sso.entrar_a_consola(page, correo, clave)
            ctx.storage_state(path=str(SESION))
            hechas = _analizar_lista(page, ctx, correo, clave, mes, lista, queda_tiempo, errores, capturas,
                                     local=context is None)
        except Exception as e:
            errores.append(f"ronda {ronda}: {e}")
            registrar_error("rm_analizar", str(e))
        finally:
            try:
                ctx.storage_state(path=str(SESION))
            except Exception:
                pass
            consola_sso.cerrar_sesion(page)
            try:
                browser.close()
            except Exception:
                pass

    quedan = len(lista) - hechas
    print(f"[rm] ronda {ronda}: {hechas} analizadas, quedan {quedan}")
    seguir = quedan > 0 and not event.get("max") and ronda < MAX_RONDAS and context is not None and hechas > 0
    if seguir:
        _seguir_en_otra_ronda(context, event, mes, ronda)
    elif errores or not quedan:
        asunto = ("⚠️" if errores else "✅") + f" Análisis de RM {mes}: {hechas} en la última ronda"
        cuerpo = [f"RM de {mes}: ronda {ronda}, {hechas} analizadas, quedan {quedan}."]
        if errores:
            cuerpo += ["", "Errores:"] + errores
        enviar_aviso(asunto, "\n".join(cuerpo), capturas=capturas)
    return {"mes": mes, "analizadas": hechas, "pendientes": quedan, "ronda": ronda}


if __name__ == "__main__":
    # Desde el Mac, en una sola sesion de Oracle y sin limite de tiempo (no encadena rondas):
    #   python3 rm_analizar.py Septiembre            -> todas las RM pendientes del mes
    #   python3 rm_analizar.py Septiembre --max 5    -> prueba con 5
    #   python3 rm_analizar.py Septiembre --tecnicos 302154 356434
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("mes", nargs="?")
    ap.add_argument("--max", type=int)
    ap.add_argument("--tecnicos", nargs="*", default=[])
    a = ap.parse_args()
    print(main({"mes": a.mes, "max": a.max, "tecnicos": a.tecnicos}))
