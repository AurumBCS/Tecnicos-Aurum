"""
Punto de entrada de AWS Lambda para la automatizacion OFS. Traduce el evento
de entrada (uno por regla de EventBridge Scheduler) en la tarea que hay que
correr, replicando el mismo dispatch que ya tenia
.github/workflows/ofs-automation.yml segun github.event.schedule.

Evento esperado (lo manda el "Input" de cada regla de EventBridge Scheduler):
  {"tarea": "mediodia"}  -> 16:00 (desde el 13/11/2026; antes 14:00), ruta del dia siguiente
  {"tarea": "tarde"}     -> 17:30, ruta del dia siguiente; martes y jueves, ademas, analisis de las RM
                            nuevas del mes con la misma sesion (ver rm_analizar.tras_ruta)
  {"tarea": "ov_prueba"} -> prueba de entrada a la app OV de inventario (manual, sin horario)
  {"tarea": "recuentos_semanal"} -> martes 10:00, control de recuentos por jefe (ver ov_recuentos.py)
  {"tarea": "recuentos_semanal", "respaldo": true} -> martes 12:00, solo si el de las 10:00 no salio
  {"tarea": "devoluciones_diario"} -> L-V 11:00, control de devoluciones por jefe (ver ov_devoluciones.py)
  {"tarea": "devoluciones_diario", "respaldo": true} -> L-V 13:00, solo si el de las 11:00 no salio
  {"tarea": "conteos_diario"} -> L-V 13:00 (desde el 26/11/2026; antes en el Mac): correo al JE por cada conteo
                                  periodico aprobado aun no enviado (ver ov_conteos.py; registro en S3)
  {"tarea": "traspasos_diario"} -> L-V 8:00, aviso de traspasos InterWorker sin completar (ver ov_traspasos.py)
  {"tarea": "traspasos_diario", "respaldo": true} -> L-V 9:30, solo si el de las 8:00 no salio
      (despues de traspasos, con la misma sesion: pre-conteo, ver ov_preconteo.py)
  {"tarea": "preconteo"} -> solo el pre-conteo (manual)
  {"tarea": "ofs_rm_prueba"} -> prueba (manual): buscar mantenimientos repetidos en Oracle (ver ofs_rm_prueba.py)
  {"tarea": "rm_analizar", "mes": "Septiembre"} -> analiza las RM del mes para el dashboard de la app y se
                                  relanza sola hasta acabar (ver rm_analizar.py)
  {"tarea": "agenda_vivo", "cierre": true} -> L-S a las 22:00: solo la producción del día (lo cerrado tras las 18:50)
                                  (+ "dia": "AAAA-MM-DD" para recalcular un día pasado a mano)
  {"tarea": "agenda_vivo"} -> L-V cada 20 min de 8:10 a 18:50 (sábado de 8:10 a 14:50): estados de los mantenimientos de hoy en la
                                  consola de Oracle para los avisos del "Cumplimiento de hoy" del JE (ver agenda_vivo.py)
  {"tarea": "ventas_resumen"} -> L-S a las 19:00: push a cada técnico con sus ventas registradas hoy (ver ventas_vivo.py;
                                  sin Oracle; + "dia": "AAAA-MM-DD" para mandarlo de otro día a mano)
  {"tarea": "upselling_envio"} -> SIN horario: envia al Microsoft Form los lotes de Upselling aprobados en
                                  la app (ver forms_upselling.py). Lo arranca la URL de funcion (ver _desde_url).
(El correo de la mañana con capturas a Mercedes se retiro el 2026-10-16.)

URL de funcion (Function URL, auth NONE): solo la usa el Apps Script de la app cuando Anna pulsa
"Enviar al Form" en Upselling. Solo acepta {"tarea": "upselling_envio" o "preconteo_lista", "token": UPS_TOKEN}; cualquier
otra cosa -> 403. Responde enseguida y se arranca a si misma de forma asincrona para enviar.

IMPORTANTE sobre reintentos (configurar en la consola, ver README): EventBridge
Scheduler invoca Lambda de forma asincrona, y por defecto Lambda reintenta
automaticamente una invocacion asincrona que falla. Un reintento de
"mediodia"/"tarde" volveria a pedir aprobacion en Authenticator y a subir el Excel.
Por eso cada "schedule" en EventBridge Scheduler debe tener su target con
"Retry policy" -> "Maximum retry attempts" = 0.
"""


def _correr(fn, nombre):
    """
    Los scripts (pensados originalmente para correr como procesos CLI en
    GitHub Actions) usan sys.exit(1) en sus rutas de error. Eso lanza
    SystemExit, que si no se atrapa aqui se propaga tal cual -- Lambda igual
    marca la invocacion como fallida, pero conviene relanzarlo como una
    excepcion con mensaje claro para que se lea bien en CloudWatch Logs.
    """
    try:
        fn()
    except SystemExit as e:
        if e.code not in (0, None):
            _aviso_fallo(nombre, f"sys.exit({e.code})")
            raise RuntimeError(
                f"{nombre} termino con error (sys.exit({e.code})); revisar el mensaje anterior en el log"
            ) from e
    except Exception as e:
        _aviso_fallo(nombre, repr(e))
        raise


def _aviso_fallo(nombre, detalle):
    """Desde el 09/12/2026 las tareas que van bien solo salen en el resumen diario: si una se cae, correo al momento."""
    try:
        from comun_ofs import enviar_aviso
        enviar_aviso(f"❌ Lambda: la tarea {nombre} falló", f"{detalle}\n\nMirar CloudWatch Logs de aurum-ofs-automatizacion.",
                     urgente=True)
    except Exception as e2:
        print(f"[aviso] no se pudo avisar del fallo de {nombre}: {e2}")


def _desde_url(event, context):
    """Llamada por la URL de funcion (botones "Enviar al Form" y "Cargar lista" de pre-conteo de la app): comprobar
    la clave y arrancar la tarea de forma asincrona, para contestar al Apps Script sin esperar."""
    import base64
    import hmac
    import json
    import os

    cuerpo = event.get("body") or ""
    if event.get("isBase64Encoded"):
        cuerpo = base64.b64decode(cuerpo).decode()
    try:
        datos = json.loads(cuerpo or "{}")
    except ValueError:
        datos = {}
    clave = os.environ.get("UPS_TOKEN", "")
    if datos.get("tarea") not in ("upselling_envio", "preconteo_lista") or not clave or not hmac.compare_digest(str(datos.get("token", "")), clave):
        return {"statusCode": 403, "body": "sin permiso"}
    import boto3

    boto3.client("lambda").invoke(FunctionName=context.function_name, InvocationType="Event",
                                  Payload=json.dumps({"tarea": datos["tarea"], "mats": datos.get("mats") or []}).encode())
    return {"statusCode": 202, "body": "tarea arrancada"}


def _cerrar_navegadores_sueltos():
    """Cierra los Chromium que hayan quedado vivos de una tarea anterior en este mismo servidor de la Lambda
    (solo corre una tarea a la vez, asi que cualquiera que haya es un resto). El 22/12/2026 un resto asi dejo
    sin memoria la pasada de agenda_vivo de las 18:40 y su navegador se cerro al segundo."""
    import os
    import signal
    yo = os.getpid()
    cerrados = 0
    for pid in os.listdir("/proc"):
        if not pid.isdigit() or int(pid) == yo:
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                cmd = f.read().replace(b"\0", b" ").decode(errors="ignore")
        except OSError:
            continue
        if "headless_shell" in cmd or "chrome" in cmd.lower():
            try:
                os.kill(int(pid), signal.SIGKILL)
                cerrados += 1
            except OSError:
                pass
    if cerrados:
        print(f"[lambda] cerrados {cerrados} procesos de navegador de una tarea anterior", flush=True)


def handler(event, context):
    import os
    if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        try:
            _cerrar_navegadores_sueltos()
        except Exception as e:
            print(f"[lambda] no se pudieron revisar los navegadores sueltos: {e}", flush=True)
    if isinstance(event, dict) and "requestContext" in event:
        return _desde_url(event, context)
    tarea = (event or {}).get("tarea")
    if tarea not in ("mediodia", "tarde", "listar_buckets", "ov_prueba", "recuentos_semanal", "devoluciones_diario", "traspasos_diario", "preconteo", "preconteo_lista", "ofs_rm_prueba", "rm_analizar", "upselling_envio", "agenda_vivo", "conteos_diario", "ventas_resumen"):
        raise ValueError(
            f"Evento invalido, falta 'tarea' (mediodia/tarde/listar_buckets/ov_prueba/recuentos_semanal/devoluciones_diario/traspasos_diario/preconteo/preconteo_lista/ofs_rm_prueba/rm_analizar/upselling_envio/agenda_vivo/conteos_diario/ventas_resumen): {event}"
        )

    if (event or {}).get("respaldo"):
        # Respaldos retirados (30/10/2026): si falla la tarea, Gustavo avisa a Claude y se lanza desde el Mac.
        # Las reglas de EventBridge siguen llamando, pero no se hace nada.
        print(f"[lambda] respaldo de {tarea} desactivado: no se hace nada")
        return {"ok": True, "respaldo": "desactivado"}

    # Festivos (festivos.py, 23/12/2026): las tareas programadas no hacen nada. Lo que se lanza a mano o desde
    # la app (pre-conteo de una lista, pruebas) sí se hace; {"forzar": true} lo fuerza igualmente.
    # En los festivos de festivos.CON_CIERRE (sábados 26/12 y 2/1) sí se hacen el cierre de las 21:00 y el resumen de
    # ventas: si algún técnico sale, sus ventas y su producción quedan registradas. El resto de festivos, nada.
    import festivos
    cierre_festivo = festivos.con_cierre() and (
        (tarea == "agenda_vivo" and (event or {}).get("cierre")) or tarea == "ventas_resumen")
    if tarea not in ("listar_buckets", "ov_prueba", "preconteo_lista", "ofs_rm_prueba") and not cierre_festivo \
            and not (event or {}).get("forzar"):
        import festivos
        if festivos.es_festivo():
            print(f"[lambda] {festivos.hoy_madrid()} es festivo: {tarea} no se hace")
            return {"ok": True, "festivo": True}

    if tarea == "listar_buckets":
        # Diagnostico de una sola vez -- ver listar_buckets.py.
        import listar_buckets

        _correr(listar_buckets.main, "listar_buckets")
    elif tarea == "ov_prueba":
        # Entrada a la app OV de inventario -- ver ov_prueba.py.
        import ov_prueba

        _correr(ov_prueba.main, "ov_prueba")
    elif tarea == "recuentos_semanal":
        # Descarga Ver Conteos de la app OV y prepara/envia el correo de cada jefe -- ver ov_recuentos.py.
        import ov_recuentos

        _correr(lambda: ov_recuentos.main(respaldo=bool(event.get("respaldo"))), "ov_recuentos")
    elif tarea == "devoluciones_diario":
        # Descarga las devoluciones al almacen de la app OV y prepara/envia el correo de cada jefe.
        import ov_devoluciones

        _correr(lambda: ov_devoluciones.main(respaldo=bool(event.get("respaldo"))), "ov_devoluciones")
    elif tarea == "traspasos_diario":
        # Avisa de los traspasos InterWorker de dias anteriores sin aceptar (tecnicos + jefes).
        import ov_traspasos

        error = None
        try:
            _correr(lambda: ov_traspasos.main(respaldo=bool(event.get("respaldo"))), "ov_traspasos")
        except Exception as e:
            error = e
        # Pre-conteo con la misma sesion de la app OV: stock de los tecnicos con conteo periodico pendiente.
        # Si falla, no afecta a traspasos (avisa por su cuenta).
        try:
            import ov_preconteo

            ov_preconteo.main()
        except Exception as e:
            print(f"[lambda] pre-conteo fallo: {e}")
        if error:
            raise error
    elif tarea == "conteos_diario":
        # Fallos de codificacion de los conteos periodicos aprobados, un correo por conteo al JE.
        import ov_conteos

        _correr(lambda: ov_conteos.main(modo=event.get("modo")), "ov_conteos")
    elif tarea == "preconteo":
        import ov_preconteo

        _correr(ov_preconteo.main, "ov_preconteo")
    elif tarea == "preconteo_lista":
        import ov_preconteo

        _correr(lambda: ov_preconteo.cargar_lista(event.get("mats") or [], je=event.get("je")), "ov_preconteo")
    elif tarea == "ofs_rm_prueba":
        # Busca unos mantenimientos repetidos en Oracle y manda capturas/observaciones/historial.
        import ofs_rm_prueba

        _correr(lambda: ofs_rm_prueba.main(event.get("parejas")), "ofs_rm_prueba")
    elif tarea == "rm_analizar":
        # Analiza las RM del mes (ficha de Oracle + reglas) y guarda el resultado en la app.
        import rm_analizar

        return rm_analizar.main(event, context)
    elif tarea == "agenda_vivo":
        # Estados en vivo de los mantenimientos de hoy (avisos de franja en la vista del JE).
        import agenda_vivo

        _correr(lambda: agenda_vivo.main(cierre=bool(event.get("cierre")), dia=event.get("dia")), "agenda_vivo")
    elif tarea == "ventas_resumen":
        import ventas_vivo
        _correr(lambda: ventas_vivo.resumen(event.get("dia")), "ventas_resumen")
        # Resumen diario de tareas a Gustavo (un solo correo con lo que fue bien y las ventas mal codificadas)
        import agenda_vivo
        _correr(lambda: agenda_vivo._post("resumen-tareas", {"key": agenda_vivo._clave(), "dia": event.get("dia")}), "resumen_tareas")
    elif tarea == "upselling_envio":
        # Envia al Microsoft Form UPSELLING el lote aprobado en la app, fila a fila.
        import forms_upselling

        _correr(lambda: forms_upselling.main(context), "forms_upselling")
    else:
        # "mediodia" (16:00) y "tarde" (17:50) hacen lo mismo: descargar la ruta
        # del dia siguiente y subirla a confirmaciones-sms. La tarde de martes y
        # jueves (dias del Excel de RM) aprovecha la misma sesion de Oracle para
        # analizar las RM nuevas del mes, si ya llego el correo.
        from datetime import datetime
        from zoneinfo import ZoneInfo

        import descargar_ruta_y_subir

        despues = None
        if tarea == "tarde" and datetime.now(ZoneInfo("Europe/Madrid")).weekday() in (1, 3):
            import rm_analizar

            despues = rm_analizar.tras_ruta(context)
        _correr(lambda: descargar_ruta_y_subir.main(despues), "descargar_ruta_y_subir")

    return {"tarea": tarea, "status": "ok"}
