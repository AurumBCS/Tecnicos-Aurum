"""
Login compartido para Oracle Field Service, usado por los scripts de
automatizacion. Hay DOS usuarios distintos de la consola:

  - Usuario "mantenimientos" (ETADIRECT_USER / ETADIRECT_PASS): exporta el
    Excel de mantenimientos (7:30am) y el de ruta del dia siguiente (2pm y
    6pm). Usado por enviar_correo_matutino.py y descargar_ruta_y_subir.py.
  - Usuario "capturas" (ETADIRECT_USER_CAPTURAS / ETADIRECT_PASS_CAPTURAS):
    solo toma las capturas de pantalla de la plantilla (7:30am). Usado por
    tomar_capturas.py.

Cada uno guarda su propia sesion (archivo distinto) para no pisarse entre
si. Credenciales: SIEMPRE desde variables de entorno, nunca en el codigo.
"""

import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

URL_LOGIN = "https://securitasdirect.etadirect.com/"

# En AWS Lambda solo /tmp es escribible (el resto del contenedor, incluida
# la carpeta del script, es de solo lectura). AWS pone AWS_LAMBDA_FUNCTION_NAME
# automaticamente en el entorno de ejecucion, asi que sirve para detectar
# Lambda sin tocar nada en local/GitHub Actions.
EN_LAMBDA = bool(os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))
CARPETA_BASE = Path("/tmp") if EN_LAMBDA else Path(__file__).parent
LOG_FILE = CARPETA_BASE / "automatizacion.log"

# Chromium necesita estos flags para arrancar dentro del contenedor de
# Lambda. --single-process es el importante: el entorno restringido de
# Lambda no soporta el modelo normal de Chromium de varios procesos
# (zygote + renderers separados) -- sin el, el navegador se cae apenas
# arranca con "Connection closed while reading from the driver" (visto en
# vivo). Los demas evitan el sandbox normal (no soportado en Lambda) y el
# uso de /dev/shm (viene muy limitado de tamaño ahi). No se aplican fuera
# de Lambda porque GitHub Actions/local ya funcionan bien sin ellos.
LAUNCH_ARGS = [
    "--no-sandbox",
    "--disable-setuid-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--single-process",
] if EN_LAMBDA else []


def lanzar_chromium(p, headless=True, intentos=3):
    """p.chromium.launch con reintentos: en Lambda Chromium a veces muere nada mas arrancar
    (SIGSEGV, "Target page, context or browser has been closed"); al segundo intento suele ir bien."""
    for n in range(1, intentos + 1):
        try:
            return p.chromium.launch(headless=headless, args=LAUNCH_ARGS)
        except Exception as e:
            if n == intentos:
                raise
            print(f"Chromium no arranco (intento {n}/{intentos}): {str(e).splitlines()[0]}; reintento en 5 s")
            time.sleep(5)


def registrar_error(script, mensaje):
    """
    Guarda un error en un log compartido (automatizacion.log), ademas de
    imprimirlo. El Programador de tareas de Windows NO guarda lo que
    imprimen los scripts, asi que sin esto un fallo silencioso (ej. el
    envio de correo, que no toca Playwright) no deja ningun rastro.
    """
    linea = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {script}: {mensaje}"
    print(linea)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(linea + "\n")
    except Exception:
        pass


def ruta_sesion(perfil):
    """Archivo de sesion guardada para un perfil ("mantenimientos", "capturas", etc)."""
    return CARPETA_BASE / f"sesion_ofs_{perfil}.json"


# Buckets/zonas del panel izquierdo a exportar uno por uno con el usuario
# de CAPTURAS (que puede exportar, pero solo bucket por bucket -- ver
# README, "modo degradado"). Sacada con `{"tarea": "listar_buckets"}` el
# 2026-09-10. Para regenerarla cuando cambien las zonas: correr esa tarea
# y pegar la seccion "sugerencia" del log aca.
#
# La lista tiene ~79 nombres pero solo ~61 tienen tecnicos -- los vacios
# no ofrecen el boton Exportar y `exportar_todos_los_buckets` los saltea
# solo, asi que sobra con dejarlos aca.
BUCKETS = [
    "Alicante Benidorm Aurum",
    "Alicante Centro Aurum",
    "Alicante Denia Aurum",
    "Bcn Baix LLobregat Aurum",
    "BCN Berga Aurum",
    "BCN Castelldefels Aurum",
    "Bcn Ciudad Centro Aurum",
    "BCN Ciudad Norte Aurum",
    "Bcn Ciudad Sur Aurum",
    "BCN Igualada Aurum",
    "BCN Maresme Centro Aurum",
    "BCN Maresme Sur Aurum",
    "BCN Mollet Aurum",
    "BCN Sabadell Aurum",
    "BCN San Cugat Aurum",
    "BCN Sitges Aurum",
    "BCN Terrassa Aurum",
    "Bolsa GTI Alzira",
    "Bolsa GTI Segovia",
    "Castellon Sur Aurum",
    "Girona Centro Aurum",
    "Girona Figueras Aurum",
    "Girona Vidreres Aurum",
    "GTI Bolsa Amposta",
    "GTI Bolsa Reus",
    "GTI Bolsa Tarragona Interior",
    "GTI Bolsa Vendrell",
    "GTI Segovia Espinar",
    "GTI Segovia Riaza",
    "Huelva Aurum",
    "LLeida Aurum",
    "LLeida Mollerusa Aurum",
    "Madrid A3 Aurum",
    "Madrid A42 Aurum",
    "Madrid A5 Aurum",
    "Madrid Alcala Meco Aurum",
    "Madrid Alcobendas Aurum",
    "Madrid Algete Aurum",
    "Madrid Bravo Murillo Aurum",
    "Madrid Carabanchel Aurum",
    "Madrid Centro Aurum",
    "Madrid Chamberi Aurum",
    "Madrid Colmenar Aurum",
    "Madrid El Escorial Aurum",
    "Madrid Las Rozas Aurum",
    "Madrid las Tablas Aurum",
    "Madrid Leganes Aurum",
    "Madrid M501 Aurum",
    "Madrid Pozuelo Aurum",
    "Madrid San Blas Aurum",
    "Madrid Sol Aurum",
    "Madrid Sur Aurum",
    "Madrid Torrejon Aurum",
    "Madrid Vicalvaro Aurum",
    "Madrid Villalba Aurum",
    "Malaga Aurum",
    "Malaga Mijas Aurum",
    "Mallorca Manacor Aurum",
    "Mallorca Palma Aurum",
    "MD Boadilla Villaviciosa Aurum",
    "Murcia Aguilas Aurum",
    "Murcia Centro Aurum",
    "Murcia Molina Aurum",
    "Murcia San Javier Aurum",
    "Segovia Aurum",
    "Sevilla Aljarafe Aurum",
    "Sevilla Centro Aurum",
    "Sevilla Lebrija Aurum",
    "Tarragona Reus Aurum",
    "Tarragona Vendrell Aurum",
    "Tenerife Capital Aurum",
    "Tenerife Granadilla Aurum",
    "Tenerife La Laguna Aurum",
    "Valencia Alzira Aurum",
    "Valencia capital Aurum",
    "Valencia Cullera Aurum",
    "Valencia Eliana Aurum",
    "Valencia norte Aurum",
    "Valencia Torrente Aurum",
]


def leer_credenciales_ofs(sufijo=""):
    """
    sufijo="" lee ETADIRECT_USER / ETADIRECT_PASS (usuario de mantenimientos).
    sufijo="_CAPTURAS" lee ETADIRECT_USER_CAPTURAS / ETADIRECT_PASS_CAPTURAS.
    """
    usuario = os.environ.get(f"ETADIRECT_USER{sufijo}")
    clave = os.environ.get(f"ETADIRECT_PASS{sufijo}")
    if not usuario or not clave:
        print(
            f"Faltan ETADIRECT_USER{sufijo} / ETADIRECT_PASS{sufijo} como "
            "variables de entorno. Revisa el README.md."
        )
        sys.exit(1)
    return usuario, clave


def _completar_formulario_login(page, usuario, clave):
    """
    Rellena usuario/contraseña y envia, asumiendo que el formulario de
    login (campos #username / #password / boton #sign-in) ya esta visible
    en la pagina actual. El campo "organization" ya viene prellenado con
    "securitasdirect" y oculto, no hace falta tocarlo.
    """
    page.wait_for_selector("#username", timeout=15000)
    page.fill("#username", usuario)
    # Las cuentas de Verisure entran por el inicio de sesion de Microsoft
    # (SSO): al escribir el usuario la consola puede no pedir contraseña y
    # redirigir a login.microsoftonline.com. En ese caso se sigue alli.
    if page.locator("#password:visible").count() > 0:
        page.fill("#password", clave)
    page.click("#sign-in")
    page.wait_for_timeout(3000)
    if es_pagina_microsoft(page):
        iniciar_sesion_microsoft(page, usuario, clave)
        page.wait_for_selector(".toaGantt-provTree", timeout=90000)
        return

    # Caso observado en vivo (causante real de las fallas del 2026-08-24/25):
    # si la cuenta ya tiene demasiadas sesiones abiertas -- por ejemplo,
    # corridas previas que fallaron y nunca cerraron sesion del lado del
    # servidor -- OFS no deja pasar directo a la consola. En su lugar
    # muestra "Maximum number of sessions exceeded" con un checkbox real
    # <input id="delsession" type="checkbox">, confirmado en vivo (el texto
    # "Delete the oldest user session and login" es solo la etiqueta
    # decorativa, un <span> sin relacion directa en el DOM). Un .click()
    # normal -- incluso con force=True -- no alcanzaba a habilitar
    # #sign-in; .check() es el metodo de Playwright pensado para
    # checkboxes y dispara los eventos internos de forma mas fiel.
    #
    # CLAVE (confirmado en vivo probando manual 2026-09-14): al marcar el
    # checkbox el campo #password queda VACIO -- hay que volver a
    # escribir la contrasena antes de apretar Sign in, si no el formulario
    # se manda vacio y la MISMA pantalla de "sesiones excedidas" se repite
    # para siempre sin importar cuantas vueltas se le den (asi es como se
    # explican las 40 vueltas identicas que no arreglaban nada). Con la
    # contrasena rellenada de nuevo, un usuario real entro a la primera.
    MAX_VUELTAS_SESIONES = 8
    for intento in range(MAX_VUELTAS_SESIONES):
        aviso_sesiones = page.get_by_text("Delete the oldest user session and login")
        if aviso_sesiones.count() == 0 or not aviso_sesiones.first.is_visible():
            if intento > 0:
                print(f"[diagnostico] aviso de sesiones liberado despues de {intento} vuelta(s)")
            break

        print(f"[diagnostico] aviso de sesiones excedidas (vuelta {intento + 1}/{MAX_VUELTAS_SESIONES}) -- marcando y confirmando")
        checkbox_borrar_sesion = page.locator("#delsession")
        try:
            checkbox_borrar_sesion.check(force=True)
        except Exception as e_diag:
            print(f"[diagnostico] Error al marcar #delsession: {e_diag}")
        page.wait_for_timeout(500)

        try:
            page.fill("#password", clave)
        except Exception as e_diag:
            print(f"[diagnostico] Error al rellenar #password de nuevo: {e_diag}")
        page.locator("#sign-in").click(force=True)
        page.wait_for_timeout(1500)
    else:
        print(f"[diagnostico] se agotaron las {MAX_VUELTAS_SESIONES} vueltas liberando sesiones -- puede seguir trabado")

    # Esperar a que cargue la consola de despacho (la tabla de tecnicos).
    page.wait_for_selector(".toaGantt-provTree", timeout=60000)


def iniciar_sesion(page, usuario, clave):
    """Navega al login desde cero y lo completa."""
    page.goto(URL_LOGIN, wait_until="networkidle")
    if es_pagina_microsoft(page):
        iniciar_sesion_microsoft(page, usuario, clave)
        page.wait_for_selector(".toaGantt-provTree", timeout=90000)
        return
    _completar_formulario_login(page, usuario, clave)


# ── Inicio de sesion de Microsoft (cuenta de Verisure) ──────────────────────
#
# La cuenta de Verisure exige un segundo paso (MFA). De las opciones que
# ofrece se usa "Aprobar una solicitud en la aplicacion Microsoft
# Authenticator": Microsoft muestra un numero de 2 digitos, se lo enviamos
# por correo a Gustavo (AVISO_EMAIL) y el lo escribe en Authenticator en el
# movil. El script NUNCA aprueba nada por su cuenta -- cada inicio de sesion
# lo aprueba una persona. La huella / llave de acceso del Mac no se usa
# (no es posible ni deseable desde un servidor).
#
# Recorrido confirmado en vivo con Gustavo (2026-10-15): correo -> "Elegir una
# forma de inicio de sesion" ([data-test-cred-id='1'] = Usar mi contraseña) ->
# contraseña (#i0118; en esa pantalla hay ademas un loginfmt .moveOffScreen
# escondido) -> "Compruebe su identidad" ([data-value=PhoneAppNotification]) ->
# numero en #idRichContext_DisplaySign -> consola (sin "¿Mantener la sesion?").
#
# Selectores de Microsoft (estables desde hace años en login.microsoftonline.com):
#   input[name=loginfmt]  correo        input[name=passwd]  contraseña
#   #idSIButton9          Siguiente / Iniciar sesion / "Si" (mantener sesion)
#   [data-value=PhoneAppNotification]   opcion "Aprobar en Authenticator"
#   #idRichContext_DisplaySign          numero a escribir en el movil
AVISO_EMAIL = os.environ.get("AVISO_EMAIL", "gustavo.perez@aurumbcs.com")
MFA_REENVIOS = 1       # si no se aprueba a tiempo, se reintenta una vez
# Que esta esperando la aprobacion (texto de los avisos). Cada tarea puede cambiarlo,
# p. ej. ov_comun.py pone "La entrada a la app OV".
MOTIVO_AVISO = "La descarga de la ruta"


def es_pagina_microsoft(page):
    from urllib.parse import urlparse
    try:
        dominio = (urlparse(page.url).hostname or "").lower()
    except Exception:
        return False
    return dominio.endswith("microsoftonline.com") or dominio.endswith("microsoft.com") or dominio.endswith("live.com")


# Avisos urgentes (al momento por correo): fallos y aprobaciones de Authenticator. El resto (tareas que acabaron bien)
# se apunta en el resumen diario de tareas del Apps Script, que sale en un solo correo tras las 21:15 (Gustavo, 09/12/2026).
_URGENTE = re.compile(r"⚠️|❌|fallo|falló|error|no se pudo|no se ha|sin hacer|no guardad|NO descargad|no hecho|Aprueba|incorrect",
                      re.IGNORECASE)


def _al_resumen(asunto, cuerpo):
    """Apunta el aviso en el resumen diario. True si quedó apuntado."""
    import json
    import urllib.request
    url, clave = os.environ.get("RECUENTOS_SCRIPT_URL"), os.environ.get("RECUENTOS_KEY")
    if not url or not clave:
        return False
    origen = "lambda" if os.environ.get("AWS_LAMBDA_FUNCTION_NAME") else "mac"
    try:
        req = urllib.request.Request(url + "?type=aviso-tarea", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"key": clave, "origen": origen, "asunto": asunto,
                                                      "cuerpo": (cuerpo or "")[:3000]}).encode())
        with urllib.request.urlopen(req, timeout=60) as r:
            ok = bool(json.loads(r.read().decode()).get("ok"))
        if ok:
            print(f"[aviso] al resumen diario: {asunto}")
        return ok
    except Exception as e:
        print(f"[aviso] no se pudo apuntar en el resumen ({e}); se manda el correo")
        return False


def enviar_aviso(asunto, cuerpo, captura=None, adjunto=None, capturas=None, urgente=None):
    """Correo corto a AVISO_EMAIL (numero de aprobacion, errores, resultado).
    captura: bytes PNG; adjunto: Path de un archivo (ej. el Excel de la ruta);
    capturas: lista de (nombre, bytes PNG) para mandar varias pantallas.
    Si no es urgente (ver _URGENTE) va al resumen diario en vez de mandarse ahora."""
    if urgente is None:
        urgente = bool(_URGENTE.search(asunto or ""))
    if not urgente and _al_resumen(asunto, cuerpo):
        return
    gmail_user = os.environ.get("GMAIL_USER")
    gmail_pass = os.environ.get("GMAIL_APP_PASSWORD")
    if not gmail_user or not gmail_pass:
        print(f"[aviso] sin GMAIL_USER/GMAIL_APP_PASSWORD -- no se envia: {asunto}")
        return
    import smtplib
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    from email.mime.image import MIMEImage
    from email.mime.application import MIMEApplication

    msg = MIMEMultipart()
    msg["From"] = gmail_user
    msg["To"] = AVISO_EMAIL
    msg["Subject"] = asunto
    msg.attach(MIMEText(cuerpo, "plain"))
    if captura:
        try:
            msg.attach(MIMEImage(captura, name="pantalla.png"))
        except Exception:
            pass
    for nombre, png in capturas or []:
        try:
            msg.attach(MIMEImage(png, name=f"{nombre}.png"))
        except Exception:
            pass
    if adjunto:
        try:
            parte = MIMEApplication(adjunto.read_bytes(), name=adjunto.name)
            parte["Content-Disposition"] = f'attachment; filename="{adjunto.name}"'
            msg.attach(parte)
        except Exception as e:
            print(f"[aviso] no se pudo adjuntar {adjunto}: {e}")
    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=20) as server:
            server.starttls()
            server.login(gmail_user, gmail_pass)
            server.sendmail(gmail_user, [AVISO_EMAIL], msg.as_string())
        print(f"[aviso] correo enviado a {AVISO_EMAIL}: {asunto}")
    except Exception as e:
        print(f"[aviso] no se pudo enviar el correo '{asunto}': {e}")


def _visible(page, selector):
    try:
        return page.locator(selector).first.is_visible()
    except Exception:
        return False


def _clic_si_visible(page, *selectores):
    for sel in selectores:
        loc = page.locator(sel)
        try:
            if loc.count() > 0 and loc.first.is_visible():
                try:
                    loc.first.click(timeout=5000)
                except Exception:
                    # Algo lo tapa (p. ej. el pie de pagina de Microsoft):
                    # se dispara el clic directamente sobre el elemento.
                    loc.first.dispatch_event("click")
                page.wait_for_timeout(1500)
                return True
        except Exception:
            continue
    return False


MS_TIEMPO_TOTAL_SEG = 6 * 60  # todo el inicio de sesion, incluida la espera de aprobacion


def _texto_pantalla(page):
    try:
        # timeout corto: si Microsoft está cambiando de pantalla, inner_text esperaba hasta 30 s
        # (21/12/2026: 42 s parado tras elegir "código de verificación", 2 de 96 inicios de sesión)
        return " ".join(page.locator("body").inner_text(timeout=3000).split())[:160]
    except Exception:
        return ""


def _campo_real(page, nombre):
    """Locator del input `nombre` que de verdad esta en pantalla, o None.

    Microsoft deja en cada pantalla copias escondidas de los otros campos
    (para los gestores de contraseñas): en la del correo hay un "passwd"
    escondido y en la de la contraseña un "loginfmt" escondido
    (.moveOffScreen, fuera de la pantalla). Playwright los da por
    "visibles", y confundirlos hacia escribir la contraseña en la pantalla
    del correo y viceversa (visto en vivo). Se exige que el campo este
    dentro de la ventana y sea editable.
    """
    loc = page.locator(f"input[name={nombre}]:not(.moveOffScreen)")
    for i in range(loc.count()):
        campo = loc.nth(i)
        try:
            if not campo.is_visible() or not campo.is_editable(timeout=2000):
                continue
            caja = campo.bounding_box()
            ancho = (page.viewport_size or {}).get("width", 1920)
            alto = (page.viewport_size or {}).get("height", 1080)
            if caja and caja["width"] > 20 and caja["height"] > 10 \
                    and 0 <= caja["x"] and caja["x"] + caja["width"] <= ancho \
                    and 0 <= caja["y"] and caja["y"] + caja["height"] <= alto:
                return campo
        except Exception:
            continue
    return None


def _escribir_como_persona(page, selector, texto):
    """Escribe tecla a tecla en el campo (Locator de _campo_real) (con .fill() la pagina de
    Microsoft a veces no registraba la contraseña y la mandaba vacia: "Please
    enter your password", visto en vivo). Devuelve cuantos caracteres quedaron."""
    campo = selector  # un Locator ya elegido con _campo_real()
    page.wait_for_timeout(800)  # animacion de entrada de la pantalla
    # focus() en vez de click(): en la Lambda el pie de pagina de Microsoft
    # (#footerLinks) queda encima del campo e intercepta los clics (visto en vivo).
    campo.focus(timeout=10000)
    campo.fill("")
    campo.press_sequentially(texto, delay=40)
    page.wait_for_timeout(300)
    try:
        escritos = len(campo.input_value())
    except Exception:
        escritos = -1
    campo.press("Enter")  # enviar con Enter (el boton tambien puede quedar tapado)
    return escritos


def codigo_totp(secreto, momento=None):
    """Codigo de 6 digitos (TOTP, RFC 6238) de la clave de una app de autenticacion."""
    import base64, hashlib, hmac, struct
    s = secreto.replace(" ", "").upper()
    clave_b = base64.b32decode(s + "=" * (-len(s) % 8))
    contador = int((momento or time.time()) // 30)
    h = hmac.new(clave_b, struct.pack(">Q", contador), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    return f"{(struct.unpack('>I', h[o:o + 4])[0] & 0x7FFFFFFF) % 1000000:06d}"


class CodigoRechazado(RuntimeError):
    """Microsoft no acepta el codigo de verificacion (TOTP) en este intento de entrada."""


def _error_microsoft(page):
    """Texto del mensaje de error que muestra Microsoft (para el registro), o ''."""
    for sel in ("#idSpan_SAOTCC_Error_OTC", "#idDiv_SAOTCC_ErrorMsg", "#field-error", "[role=alert]", "[aria-live=assertive]"):
        try:
            l = page.locator(sel)
            if l.count():
                t = l.first.inner_text(timeout=1000).strip()
                if t:
                    return " ".join(t.split())[:200]
        except Exception:
            pass
    return ""


def iniciar_sesion_microsoft(page, correo, clave):
    """Inicio de sesion de Microsoft. Si Microsoft no acepta el codigo de verificacion
    (visto el 21/12 en la Lambda a las 14:40 y 15:10, tras tardar mas de un minuto en mostrar
    la casilla del codigo; con la misma clave el Mac entraba bien), se empieza el inicio de
    sesion otra vez desde cero, una sola vez y sin volver a mandar el aviso de aprobacion."""
    inicio = page.url
    try:
        return _iniciar_sesion_microsoft(page, correo, clave)
    except CodigoRechazado as e:
        print(f"[microsoft] {e} -- se empieza el inicio de sesion otra vez")
    page.wait_for_timeout(int((30 - time.time() % 30 + 1) * 1000))   # siguiente intervalo de 30 s
    page.goto(inicio, wait_until="domcontentloaded")
    return _iniciar_sesion_microsoft(page, correo, clave, reintento=True)


def _iniciar_sesion_microsoft(page, correo, clave, reintento=False):
    """
    Completa el inicio de sesion de Microsoft con correo + contraseña y
    aprobacion en Microsoft Authenticator. Lanza RuntimeError con un mensaje
    claro si algo no sale como se espera (el que llama manda la captura).

    Funciona como un bucle "mira la pantalla y haz lo que toque", porque
    Microsoft cambia el orden de las pantallas segun la cuenta y el dispositivo
    (visto en vivo: a veces salta directo a la llave de acceso/huella, y al
    cancelarla vuelve a pedir el correo). Cada pantalla nueva se anota en el
    log para poder diagnosticar.
    """
    correo_ms = (os.environ.get("MS_EMAIL") or correo).strip()
    # El correo se muestra completo en el log (a peticion de Gustavo); la
    # contraseña nunca se muestra.
    correo_oculto = correo_ms
    print(f"[microsoft] usuario: {correo_ms} ({len(correo_ms)} caracteres)")

    limite = time.time() + MS_TIEMPO_TOTAL_SEG
    ultima_pantalla = None
    numero_avisado = None
    aviso_sin_numero = False
    reenvios = 0
    contrasena_enviada = 0
    correo_enviado = 0
    cancelaciones_fido = 0
    selecciones_cuenta = 0
    # MS_TOTP_SECRET (solo en el Mac, del Llavero): en vez de esperar la aprobacion en el
    # movil se usa "codigo de verificacion" de una app de autenticacion registrada en la cuenta.
    totp = os.environ.get("MS_TOTP_SECRET", "").strip()
    codigos_enviados = []

    while time.time() < limite:
        page.wait_for_timeout(2000)
        # Terminado solo cuando ya estamos de vuelta en la consola de Oracle
        # (Microsoft puede pasar por otras direcciones suyas, p. ej. la de
        # "Let's keep your account secure" / mysignins).
        # Ojo: mirar SOLO el dominio -- la direccion de Microsoft lleva la de
        # Oracle dentro como parametro (RelayState=...oraclecloud.com...).
        from urllib.parse import urlparse
        dominio = (urlparse(page.url).hostname or "").lower()
        # (oraclecloudapps.com = app OV de inventario, que a veces vuelve directa sin pasar por Oracle Identity;
        # forms.cloud.microsoft / forms.office.com = Form de Upselling, ver forms_upselling.py)
        if dominio.endswith(("oraclecloud.com", "oraclecloudapps.com", "etadirect.com",
                             "forms.cloud.microsoft", "forms.office.com")):
            print("[microsoft] inicio de sesion completado")
            return

        pantalla = _texto_pantalla(page)
        if pantalla != ultima_pantalla:
            host = page.url.split("/")[2] if "//" in page.url else page.url
            print(f"[microsoft] pantalla ({host}): {pantalla!r}")
            ultima_pantalla = pantalla

        # Llave de acceso / huella: no es posible en un servidor -> cancelar
        if "/bridge/fido" in page.url:
            from urllib.parse import urlparse, parse_qs
            cancel = parse_qs(urlparse(page.url).query).get("cancelUrl", [""])[0]
            cancelaciones_fido += 1
            if cancelaciones_fido > 3:
                raise RuntimeError("Microsoft insiste en la llave de acceso/huella y no ofrece la contraseña")
            print("[microsoft] llave de acceso/huella -- se cancela")
            if cancel:
                page.goto(cancel, wait_until="domcontentloaded")
            else:
                page.go_back()
            continue

        # Errores claros
        if _visible(page, "#usernameError"):
            raise RuntimeError(f"Microsoft no reconoce el usuario {correo_oculto}")
        if _visible(page, "#passwordError"):
            error_txt = page.locator("#passwordError").first.inner_text().strip()
            # "Please enter your password" = el campo llego vacio (la pagina no
            # registro lo escrito) -> se reintenta abajo; otro texto = contraseña mala
            if "enter your password" not in error_txt.lower() and "escriba su contraseña" not in error_txt.lower():
                raise RuntimeError(f"Microsoft rechazo la contraseña (revisa ETADIRECT_PASS en la Lambda): {error_txt}")
        if _visible(page, "#idDiv_SAASDS_Title"):
            raise RuntimeError("La solicitud de Authenticator fue rechazada")

        # "Selección de la cuenta" / "Pick an account": aparece cuando se reutiliza una sesion
        # guardada que Microsoft ya no da por buena pero recuerda la cuenta (visto en vivo
        # 2026-10-19 con la app OV). Se pulsa la cuenta; si se repite, "Usar otra cuenta".
        if _visible(page, "#tilesHolder") or any(t in pantalla for t in ("Selección de la cuenta", "Pick an account", "Elegir una cuenta")):
            selecciones_cuenta += 1
            print(f"[microsoft] seleccion de cuenta (vez {selecciones_cuenta})")
            if selecciones_cuenta <= 2 and _clic_si_visible(page, f"[data-test-id='{correo_ms}']", f"text={correo_ms}"):
                continue
            if _clic_si_visible(page, "#otherTile", "text=Usar otra cuenta", "text=Use another account"):
                continue
            raise RuntimeError("Microsoft muestra la seleccion de cuenta y no se pudo elegir la cuenta")

        # "Let's keep your account secure" (Microsoft propone registrar otro
        # metodo de verificacion) -> "Not now" / "Ahora no" (confirmado en vivo)
        if _clic_si_visible(
            page,
            "#btnAskLater", "a#btnAskLater",
            "text=Not now", "text=Ahora no", "text=Skip setup", "text=Omitir la configuración",
        ):
            print("[microsoft] 'Let's keep your account secure' -> Not now")
            continue

        # "¿Mantener la sesion iniciada?" -> Si
        if _visible(page, "#KmsiCheckboxField") or _visible(page, "#KmsiDescription"):
            _clic_si_visible(page, "#idSIButton9")
            continue

        # Codigo de verificacion (TOTP): campo del codigo -> escribirlo
        if totp:
            campo_otc = page.locator("input[name=otc]:visible, #idTxtBx_SAOTCC_OTC:visible").first
            if campo_otc.count():
                if codigos_enviados:
                    error_ms = _error_microsoft(page)
                    if error_ms:
                        print(f"[microsoft] mensaje de Microsoft: {error_ms!r}")
                if len(codigos_enviados) >= 3:
                    raise CodigoRechazado("Microsoft no acepta el codigo de verificacion")
                codigo = codigo_totp(totp)
                if codigo in codigos_enviados:   # mismo intervalo de 30 s: esperar al siguiente
                    page.wait_for_timeout(int((30 - time.time() % 30 + 1) * 1000))
                    codigo = codigo_totp(totp)
                try:
                    campo_otc.fill(codigo, timeout=5000)
                except Exception as e:   # la casilla cambio o desaparecio al ir a escribir: volver a mirar
                    print(f"[microsoft] la casilla del codigo cambio al escribir: {type(e).__name__}")
                    continue
                codigos_enviados.append(codigo)
                print(f"[microsoft] codigo de verificacion escrito (intento {len(codigos_enviados)})")
                _clic_si_visible(page, "#idSubmit_SAOTCC_Continue", "input[type=submit]")
                continue
            # Lista de metodos: "Usar un codigo de verificacion"
            if _clic_si_visible(page, "[data-value=PhoneAppOTP]", "text=Use a verification code",
                                "text=Usar un código de verificación"):
                print("[microsoft] metodo: codigo de verificacion")
                continue
            # Si salta directo a la aprobacion en el movil: "Iniciar sesion de otra forma"
            if _visible(page, "#idRichContext_DisplaySign") or _visible(page, "#idDiv_SAOTCAS_Title"):
                if _clic_si_visible(page, "#signInAnotherWay", "text=I can't use my Microsoft Authenticator app right now",
                                    "text=No puedo usar la aplicación Microsoft Authenticator en este momento"):
                    print("[microsoft] se pide otra forma de verificar (codigo)")
                    continue

        # Numero de aprobacion en pantalla -> avisar por correo (una vez por numero)
        if _visible(page, "#idRichContext_DisplaySign"):
            numero = page.locator("#idRichContext_DisplaySign").first.inner_text().strip()
            if numero and numero != numero_avisado:
                numero_avisado = numero
                enviar_aviso(
                    f"Aprueba en Authenticator: {numero}",
                    f"{MOTIVO_AVISO} ({datetime.now().strftime('%H:%M')}) esta esperando tu aprobacion.\n\n"
                    f"Abre la notificacion de Microsoft Authenticator en el movil y escribe: {numero}\n\n"
                    "Tienes unos 2 minutos.",
                )
            continue

        # La solicitud caduco sin respuesta -> pedir otra (una vez)
        if _visible(page, "#idA_SAASTO_Resend") or _visible(page, "#idDiv_SAASTO_Title"):
            if reenvios >= MFA_REENVIOS:
                raise RuntimeError("No se aprobo el inicio de sesion en Microsoft Authenticator a tiempo")
            reenvios += 1
            numero_avisado = None
            print("[microsoft] la aprobacion caduco -- se pide otra")
            if not _clic_si_visible(page, "#idA_SAASTO_Resend", "text=Send another request",
                                    "text=Enviar otra solicitud"):
                raise RuntimeError("La aprobacion caduco y no aparecio el boton para pedir otra")
            continue

        # "We're having trouble locating your account. Which type of account do you want to use?" (14/12/2026):
        # Microsoft no sabe si el correo es de empresa o personal -> "Work or school account" (cuenta de Verisure)
        if "trouble locating your account" in pantalla or "Which type of account" in pantalla \
                or "qué tipo de cuenta" in pantalla.lower():
            if _clic_si_visible(page, "#aadTile", "#aadTileTitle", "text=Work or school account",
                                "text=Cuenta profesional o educativa"):
                print("[microsoft] tipo de cuenta: profesional")
                continue

        # Lista de metodos: elegir "Aprobar en Microsoft Authenticator"
        if _clic_si_visible(
            page,
            "[data-value=PhoneAppNotification]",
            "text=Approve a request on my Microsoft Authenticator app",
            "text=Aprobar una solicitud en la aplicación Microsoft Authenticator",
        ):
            continue

        # Contraseña
        campo_clave = _campo_real(page, "passwd")
        if campo_clave is not None:
            if contrasena_enviada >= 3:
                raise RuntimeError("Microsoft sigue pidiendo la contraseña")
            try:
                escrito = _escribir_como_persona(page, campo_clave, clave)
            except Exception as e:
                print(f"[microsoft] el campo de la contraseña desaparecio al escribir: {str(e).splitlines()[0][:120]}")
                continue
            print(f"[microsoft] contraseña escrita: {escrito} de {len(clave)} caracteres")
            contrasena_enviada += 1
            continue

        # Correo. Ojo: la pantalla de CONTRASEÑA tambien trae un campo
        # loginfmt escondido fuera de la pantalla (.moveOffScreen, para los
        # gestores de contraseñas) -- por eso la contraseña se mira ANTES y
        # aqui se excluye ese campo (escribir ahi mandaba la contraseña vacia).
        campo_correo = _campo_real(page, "loginfmt")
        if campo_correo is not None:
            correo_enviado += 1
            if correo_enviado > 3:
                raise RuntimeError("Microsoft vuelve una y otra vez a pedir el correo (bucle) -- ver pantallas en el log")
            try:
                _escribir_como_persona(page, campo_correo, correo_ms)
            except Exception as e:
                # El campo estaba y desaparecio al ir a escribir (Microsoft cambio de pantalla solo):
                # 17/12 21:00 agenda_vivo fallo con "Locator.focus: Timeout". Se vuelve a mirar la pantalla.
                print(f"[microsoft] el campo del correo desaparecio al escribir: {str(e).splitlines()[0][:120]}")
                continue
            print("[microsoft] correo escrito")
            continue

        # Pantallas donde hay que elegir otra forma (llave de acceso por defecto,
        # codigo de 6 digitos, etc.) -> "Usar mi contraseña" / "Otra manera"
        if _clic_si_visible(
            page,
            # "Elegir una forma de inicio de sesion": 1 = Usar mi contraseña,
            # 7 = llave de acceso/huella (confirmado en vivo 2026-10-15)
            "[data-test-cred-id='1']",
            "#idA_PWD_SwitchToPassword",
            "text=Use your password", "text=Usar mi contraseña",
            "#signInAnotherWay",
            "text=Sign in another way", "text=Iniciar sesión de otra manera",
            "text=Other ways to sign in", "text=Otras formas de iniciar sesión",
            "text=I can't use my Microsoft Authenticator app right now",
        ):
            continue

        # Aprobacion pendiente sin numero visible -> avisar una vez
        if contrasena_enviada and not aviso_sin_numero and not reintento and numero_avisado is None \
                and ("Authenticator" in pantalla or "approve" in pantalla.lower() or "aprob" in pantalla.lower()):
            aviso_sin_numero = True
            enviar_aviso(
                "Aprueba el inicio de sesion en Authenticator",
                f"{MOTIVO_AVISO} esta esperando tu aprobacion en Microsoft Authenticator.\n\n"
                f"Pantalla actual: {pantalla}",
                page.screenshot(),
            )

    raise RuntimeError(f"El inicio de sesion de Microsoft no termino a tiempo. Ultima pantalla: {ultima_pantalla!r}")


def abrir_sesion_ofs(context, page, usuario, clave, archivo_sesion):
    """
    Reutiliza la sesion guardada (archivo_sesion) si sigue vigente; si
    expiro, inicia sesion normal. Cada usuario (mantenimientos, capturas)
    usa su propio archivo_sesion para no pisarse entre si.

    Caso observado en vivo (y causante de una falla real en produccion): si
    la sesion expiro solo a medias, la consola muestra un dialogo
    "Timeout de sesión" pidiendo unicamente la contraseña de nuevo (sin
    campo de usuario), con un boton "Cerrar sesión" -- pero la tabla de
    tecnicos (".toaGantt-provTree") puede seguir presente en el DOM
    *detras* de ese dialogo, asi que revisar solo su presencia no alcanza
    para saber si la sesion sigue vigente. Por eso aqui se revisa PRIMERO,
    siempre, si el dialogo de timeout esta visible, antes de asumir que la
    sesion esta bien. Ese clic en "Cerrar sesión" YA redirige solo al
    formulario de login completo — por eso NO se vuelve a llamar
    page.goto() despues del clic (hacerlo competia con la propia
    redireccion del clic y producia net::ERR_ABORTED); simplemente se
    completa el formulario que queda visible.
    """
    if archivo_sesion.exists():
        page.goto(URL_LOGIN, wait_until="networkidle")

        cerrar_sesion_btn = page.locator(
            "button:has-text('Cerrar sesión'), button:has-text('Log Out'), button:has-text('Sign Out')"
        )
        if cerrar_sesion_btn.count() > 0 and cerrar_sesion_btn.first.is_visible():
            cerrar_sesion_btn.first.click()
            page.wait_for_load_state("networkidle")
            _completar_formulario_login(page, usuario, clave)
        else:
            sesion_vigente = page.locator(".toaGantt-provTree:visible").count() > 0
            if not sesion_vigente:
                iniciar_sesion(page, usuario, clave)
    else:
        iniciar_sesion(page, usuario, clave)

    # Guarda la sesion fresca para la proxima corrida
    context.storage_state(path=str(archivo_sesion))


def _escribir_y_elegir_jet(page, texto_busqueda, texto_opcion, timeout_ms=10000):
    """
    Escribe `texto_busqueda` en un combobox de Oracle JET ya abierto y hace
    clic en la sugerencia cuyo texto es exactamente `texto_opcion`. Con
    Enter el panel se cierra por completo en vez de seleccionar la opcion
    (visto en vivo), asi que hay que clickear la sugerencia directamente.

    No se asume ninguna clase/contenedor especifico (los distintos campos
    de "Vista" usan variantes de widget con clases distintas) -- se busca
    por texto en toda la pagina y se toma el primer elemento que sea
    realmente visible, ignorando coincidencias ocultas de listbox de otros
    campos.
    """
    page.keyboard.type(texto_busqueda)
    page.wait_for_timeout(800)

    candidatos = page.get_by_text(texto_opcion, exact=True)
    tiempo_restante = timeout_ms
    paso = 200
    while tiempo_restante > 0:
        for i in range(candidatos.count()):
            el = candidatos.nth(i)
            if el.is_visible():
                el.click(force=True)
                return
        page.wait_for_timeout(paso)
        tiempo_restante -= paso

    raise RuntimeError(f"No aparecio ninguna opcion visible con el texto '{texto_opcion}'")


def aplicar_filtro_aurum(page):
    """
    Aplica el filtro de "Vista" -> Filtros: Empresa Contratista -> AURUM,
    necesario para que la consola muestre solo tecnicos/actividades de
    AURUM (sin esto, la vista trae tecnicos de otras empresas mezclados).

    NO VERIFICADO en vivo todavia (escrito a partir de una captura de
    pantalla del panel "Vista", no de inspeccion del DOM real). Probar
    con headless=False; si falla, avisar en que paso exacto se traba
    para ajustar el selector correspondiente aqui.
    """
    page.get_by_role("button", name="Vista", exact=True).click()
    page.wait_for_timeout(500)

    # El desplegable "Filtros" viene por defecto en "*" (todos). Hay que
    # abrirlo y buscar "Empresa Contratista" en la lista (puede requerir
    # scroll). Se hace siempre, sin detectar "ya aplicado", porque el
    # panel "Vista" reinicia su estado en cada carga de pagina.
    #
    # El <input role="combobox"> real de estos selects de Oracle JET esta
    # tecnicamente presente pero Playwright lo marca "no visible" (queda
    # detras de un contenedor decorativo que es lo que se ve en pantalla),
    # por eso se usa force=True para saltar esa verificacion y hacer clic
    # igual -- el manejador de clic esta atado al input real.
    page.get_by_label("Filtros").first.click(force=True)
    page.wait_for_timeout(300)
    # Borra el "*" que trae por defecto antes de escribir, si no queda
    # "*Emp" y no filtra nada.
    page.keyboard.press("Control+A")
    page.keyboard.press("Backspace")
    _escribir_y_elegir_jet(page, "Emp", "Empresa Contratista")
    page.wait_for_timeout(500)

    # El campo que aparece debajo (para elegir el valor del filtro) es
    # otro combobox de Oracle JET (no un <input> normal): hay que abrirlo
    # con clic y luego escribir para buscar la opcion, no se puede usar
    # .fill() directo.
    combobox = page.get_by_label("Empresa Contratista").first
    combobox.click(force=True)
    page.wait_for_timeout(300)
    _escribir_y_elegir_jet(page, "AUR", "AURUM")
    page.wait_for_timeout(300)

    # Asegurar que "Aplicar jerárquicamente" este marcado
    checkbox = page.get_by_role("checkbox", name="Aplicar jerárquicamente")
    if checkbox.count() > 0 and not checkbox.is_checked():
        checkbox.check()

    page.get_by_role("button", name="Aplicar", exact=True).click()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(1000)


def exportar_excel(page, ruta_destino):
    """
    Abre el menu "Acciones" y hace clic en "Exportar" para descargar el
    Excel de actividades/mantenimientos del dia mostrado en la consola,
    y lo guarda en ruta_destino. Usado tanto para el Excel de mantenimientos
    adjunto al correo de las 7:30am como para la ruta del dia siguiente
    en el script de las 17:30.

    El texto "Acciones" / "Exportar" esta confirmado (visto en captura real
    de la consola). Lo que falta verificar es si "Exportar" descarga el
    archivo directo o abre antes un dialogo con opciones; si abre un
    dialogo, hay que agregar aqui el paso para confirmarlo.
    """
    page.get_by_text("Acciones", exact=True).click()
    with page.expect_download() as descarga_info:
        page.get_by_text("Exportar", exact=True).click()
    descarga = descarga_info.value
    descarga.save_as(str(ruta_destino))
    return ruta_destino


# ── Exportacion por buckets (modo degradado, usuario de CAPTURAS) ───────────
#
# El usuario de mantenimientos podia exportar TODO de una con el filtro
# AURUM. El de capturas no: hay que entrar bucket por bucket y exportar
# cada uno. Estas funciones recorren BUCKETS, exportan los que tienen
# tecnicos, y pegan todos los .xlsx en uno solo (mismo formato/columnas
# que traia el export original -- confirmado con Gustavo).


def _encontrar_visible_en_panel(page, texto, intentos=15):
    """
    Devuelve la coincidencia VISIBLE de `texto` en el panel izquierdo,
    haciendo scroll de rueda de mouse si hace falta. Igual que en
    tomar_capturas: un mismo nombre puede aparecer varias veces en el DOM
    (copias ocultas), hay que quedarse con la que este visible, no con la
    primera. Devuelve None si no aparece ninguna visible tras los intentos.
    """
    candidatos = page.get_by_text(texto, exact=False)
    for _ in range(intentos):
        for i in range(candidatos.count()):
            c = candidatos.nth(i)
            if c.is_visible():
                return c
        page.mouse.move(200, 400)
        page.mouse.wheel(0, 400)
        page.wait_for_timeout(300)
    return None


# Cuantas veces mas hay que volcar el HTML del dialogo de descarga al log
# (diagnostico, solo las primeras). Lista de un elemento para poder
# mutarla desde dentro de la funcion.
_DIAG_DIALOGO_RESTANTES = [3]


def _cerrar_dialogos(page):
    """
    Cierra cualquier dialogo/overlay de Oracle JET que haya quedado
    abierto (el de descarga sobre todo) -- si no, su capa transparente
    tapa el panel y todos los clics siguientes fallan con
    "subtree intercepts pointer events" (visto en vivo 2026-09-10).
    """
    for _ in range(3):
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)
        except Exception:
            break
    try:
        cerrar = page.locator(".oj-dialog-close-icon:visible, button[title='Cerrar']:visible")
        for i in range(cerrar.count()):
            try:
                cerrar.nth(i).click()
                page.wait_for_timeout(150)
            except Exception:
                pass
    except Exception:
        pass


def _bajar_desde_dialogo(page, ruta_destino):
    """
    Tras clickear "Exportar", OFS abre un dialogo de descarga
    (id contiene 'download-file-dialog'). Hay que apretar algo adentro
    (un link o un boton) para que el archivo baje de verdad. Como no
    tenemos confirmado el selector exacto, se vuelca el HTML del dialogo
    al log las primeras veces y se prueban varios candidatos.
    Devuelve True si logro guardar el archivo.
    """
    dialogo = page.locator(
        "[id*='download-file-dialog'], .oj-dialog:visible"
    ).first
    try:
        dialogo.wait_for(state="visible", timeout=8000)
    except Exception:
        return False  # no aparecio dialogo -> quizas fue descarga directa

    if _DIAG_DIALOGO_RESTANTES[0] > 0:
        _DIAG_DIALOGO_RESTANTES[0] -= 1
        try:
            print(f"[buckets][diag] HTML del dialogo de descarga: {dialogo.evaluate('el => el.outerHTML')!r}")
        except Exception as e:
            print(f"[buckets][diag] no se pudo leer el HTML del dialogo: {e}")

    candidatos = [
        dialogo.locator("a[href]"),
        dialogo.get_by_role("button", name=re.compile("descargar|download|guardar|aceptar|ok", re.I)),
        dialogo.locator("button:visible, .oj-button:visible"),
    ]
    for cand in candidatos:
        try:
            if cand.count() == 0:
                continue
            with page.expect_download(timeout=60000) as info:
                cand.first.click()
            info.value.save_as(str(ruta_destino))
            return True
        except Exception:
            continue
    return False


def _exportar_un_bucket(page, nombre, ruta_destino):
    """
    Selecciona el bucket `nombre` y, si ofrece Acciones -> Exportar (o
    sea, tiene tecnicos), baja su Excel a `ruta_destino`. Devuelve
    ruta_destino si exporto, None si el bucket no tiene tecnicos o algo
    fallo (se registra el error pero NO se corta el recorrido -- un
    bucket roto no debe tumbar los otros 60).
    """
    _cerrar_dialogos(page)

    entrada = _encontrar_visible_en_panel(page, nombre)
    if entrada is None:
        registrar_error("exportar_buckets", f"no aparece el bucket '{nombre}' en el panel")
        return None

    try:
        entrada.click(force=True)
        page.wait_for_timeout(1200)

        acciones = page.get_by_text("Acciones", exact=True)
        if acciones.count() == 0 or not acciones.first.is_visible():
            return None  # bucket sin tecnicos -> no hay menu de acciones

        # force=True: un dialogo residual de una exportacion anterior
        # puede quedar tapando la pantalla un instante (transparente pero
        # intercepta clics) -- visto en vivo, tumbaba estos dos clics con
        # "subtree intercepts pointer events" en buckets que SI tenian
        # tecnicos, marcandolos mal como "sin tecnicos".
        acciones.first.click(force=True)
        page.wait_for_timeout(400)
        exportar = page.get_by_text("Exportar", exact=True)
        if exportar.count() == 0 or not exportar.first.is_visible():
            _cerrar_dialogos(page)
            return None

        # "Exportar" puede bajar el archivo directo O abrir un dialogo.
        # Se prueba primero descarga directa (timeout corto); si no,
        # se maneja el dialogo.
        try:
            with page.expect_download(timeout=4000) as info:
                exportar.first.click(force=True)
            info.value.save_as(str(ruta_destino))
            _cerrar_dialogos(page)
            return ruta_destino
        except Exception:
            pass

        if _bajar_desde_dialogo(page, ruta_destino):
            _cerrar_dialogos(page)
            return ruta_destino

        registrar_error("exportar_buckets", f"'{nombre}': se clickeo Exportar pero no bajo el archivo")
        _cerrar_dialogos(page)
        return None
    except Exception as e:
        registrar_error("exportar_buckets", f"fallo exportando '{nombre}': {e}")
        _cerrar_dialogos(page)
        return None


def _pegar_excels(rutas, ruta_final):
    """
    Pega varios .xlsx en uno solo, con los valores (sin formato -- no
    hace falta, es para adjuntar en un correo). Arma un libro NUEVO desde
    cero en vez de reusar el primer archivo como base: abrir un .xlsx de
    Oracle en modo escritura completa dispara un bug conocido de openpyxl
    ("list index out of range" al parsear su hoja de estilos, visto en
    vivo 2026-09-14) -- leer siempre con read_only=True lo evita.

    Un archivo individual roto no tumba el resto: se registra y se
    saltea, se sigue con los demas.
    """
    from openpyxl import Workbook, load_workbook

    wb_final = Workbook()
    ws_final = wb_final.active
    encabezado_puesto = False

    for ruta in rutas:
        try:
            wb = load_workbook(str(ruta), read_only=True, data_only=True)
            ws = wb.active
            for j, fila in enumerate(ws.iter_rows(values_only=True)):
                if j == 0:
                    if encabezado_puesto:
                        continue  # encabezado repetido de este archivo
                    encabezado_puesto = True
                ws_final.append(list(fila))
            wb.close()
        except Exception as e:
            registrar_error("exportar_buckets", f"no se pudo leer '{ruta}' para pegar: {e}")
            continue

    if not encabezado_puesto:
        raise RuntimeError("Ningun archivo de bucket se pudo leer para armar el Excel final")

    wb_final.save(str(ruta_final))
    return ruta_final


def exportar_todos_los_buckets(page, carpeta_tmp, ruta_final):
    """
    Recorre BUCKETS, exporta cada uno que tenga tecnicos a un archivo
    temporal en `carpeta_tmp`, y los pega todos en `ruta_final`.
    Devuelve (ruta_final, cantidad_exportada, cantidad_salteada).
    Lanza RuntimeError solo si NINGUN bucket exporto (senal de que algo
    esta mal de fondo: acceso, selectores, etc).
    """
    carpeta_tmp = Path(carpeta_tmp)
    carpeta_tmp.mkdir(parents=True, exist_ok=True)

    # Un clic bloqueado no debe costar los 30s por defecto -- con ~79
    # buckets eso revienta el presupuesto de tiempo.
    page.set_default_timeout(15000)

    # Presupuesto de tiempo: la Lambda corta a los 15 min. Se deja ~12 min
    # para el recorrido y ~3 para pegar + mandar el correo. Si se acaba,
    # se arma el Excel con lo que se haya podido bajar.
    limite = time.monotonic() + 12 * 60

    exportados = []
    for i, nombre in enumerate(BUCKETS):
        if time.monotonic() > limite:
            print(f"[buckets] se acabo el tiempo en el bucket {i + 1}/{len(BUCKETS)} -- se sigue con lo que hay")
            break
        destino = carpeta_tmp / f"bucket_{i:03d}.xlsx"
        if _exportar_un_bucket(page, nombre, destino):
            exportados.append(destino)
            print(f"[buckets] {i + 1}/{len(BUCKETS)} exportado: {nombre}")
        else:
            print(f"[buckets] {i + 1}/{len(BUCKETS)} salteado (sin tecnicos/error): {nombre}")

    if not exportados:
        raise RuntimeError(
            "Ningun bucket exporto -- revisar acceso del usuario de capturas "
            "y los selectores de Acciones/Exportar en exportar_buckets."
        )

    _pegar_excels(exportados, ruta_final)
    salteados = len(BUCKETS) - len(exportados)
    print(f"[buckets] === {len(exportados)} exportados, {salteados} salteados -> {ruta_final}")
    return ruta_final, len(exportados), salteados
