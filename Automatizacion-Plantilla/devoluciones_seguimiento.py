"""
Seguimiento de las devoluciones en Recibo Pendiente (Gustavo, 03/12/2026).

Cada día, con las 3 listas que ya descarga ov_devoluciones.py (Borrador, Completado y Recibo
Pendiente), se compara con lo que había el día anterior:
  - sigue en Recibo Pendiente           -> se cuentan los días que lleva;
  - pasa a Completado                    -> el almacén la procesó (se apunta el día y los días que tardó);
  - vuelve a Borrador                    -> se apunta aparte;
  - desaparece de las 3 listas           -> NO se procesó: aviso a Gustavo.

La app OV no da la fecha en que se completa, así que el cambio se fecha el día del control (11:00).
El registro va en S3 (devoluciones_seguimiento.json) en la Lambda y en devoluciones/seguimiento.json en
el Mac. Solo guarda número de devolución, matrícula del técnico, tipo y fechas (sin datos de clientes).

Seguridad: si alguna lista no se descargó entera (filas del Excel distintas del total que muestra la app),
ese día no se marca nada como desaparecido, para no dar falsos avisos.
"""

import json
import re
from datetime import date, timedelta

import pandas as pd

from comun_ofs import CARPETA_BASE, EN_LAMBDA
from devoluciones_por_jefe import REASIGNAR_JDE, leer_devoluciones

CLAVE_S3 = "devoluciones_seguimiento.json"
LOCAL = CARPETA_BASE / "devoluciones" / "seguimiento.json"
GUARDAR_CERRADAS = 120      # días que se guardan las ya cerradas (completadas, desaparecidas...)
LISTAR_CERRADAS = 30        # días de cerradas que salen en la hoja del Excel
LARGA = 15                  # días en recibo pendiente que ya se consideran muchos


def _total(texto):
    """'1 - 16 de 1337' -> 1337."""
    m = re.search(r"de\s+(\d+)", str(texto or ""))
    return int(m.group(1)) if m else None


def cargar():
    """Devuelve el registro. En la Lambda, si no se puede leer S3 lanza error (mejor no comparar)."""
    if EN_LAMBDA:
        from ov_comun import _s3
        cliente, bucket = _s3()
        if not cliente:
            raise RuntimeError("sin SESION_BUCKET")
        try:
            obj = cliente.get_object(Bucket=bucket, Key=CLAVE_S3)
        except cliente.exceptions.NoSuchKey:
            return {}
        return json.loads(obj["Body"].read().decode("utf-8"))
    return json.loads(LOCAL.read_text(encoding="utf-8")) if LOCAL.exists() else {}


def guardar(reg):
    datos = json.dumps(reg, ensure_ascii=False, indent=1)
    if EN_LAMBDA:
        from ov_comun import _s3
        cliente, bucket = _s3()
        cliente.put_object(Bucket=bucket, Key=CLAVE_S3, Body=datos.encode("utf-8"),
                           ServerSideEncryption="AES256", ContentType="application/json")
    else:
        LOCAL.parent.mkdir(parents=True, exist_ok=True)
        LOCAL.write_text(datos, encoding="utf-8")


def actualizar(reg, borr, comp, pend, hoy, completas=True):
    """Compara las listas de hoy con el registro. Devuelve {nuevas, completadas, borrador, desaparecidas}."""
    hoy_s = hoy.isoformat()
    primera = not reg
    P = {r["Devolución"]: r for _, r in pend.iterrows()}
    C, D = set(comp["Devolución"]), set(borr["Devolución"])
    cambios = {"nuevas": [], "completadas": [], "borrador": [], "desaparecidas": []}
    for n, r in P.items():
        e = reg.get(n)
        if e is None:
            reg[n] = {"mat": r["Matrícula"], "tipo": r["Tipo"],
                      "creado": r["Creado"].isoformat() if r["Creado"] else "",
                      # el primer día no se sabe desde cuándo estaba: se toma la fecha de creación
                      "desde": (r["Creado"].isoformat() if (primera and r["Creado"]) else hoy_s),
                      "estado": "pendiente", "visto": hoy_s}
            if not primera:
                cambios["nuevas"].append(n)
        else:
            e["visto"] = hoy_s
            if e["estado"] != "pendiente":          # reapareció (p. ej. vuelve de borrador)
                e["estado"] = "pendiente"
                e.pop("fin", None)
    for n, e in reg.items():
        if e["estado"] != "pendiente" or n in P:
            continue
        if n in C:
            e.update(estado="completada", fin=hoy_s)
            cambios["completadas"].append(n)
        elif not completas:
            continue
        elif n in D:
            e.update(estado="borrador", fin=hoy_s)
            cambios["borrador"].append(n)
        else:
            e.update(estado="desaparecida", fin=hoy_s)
            cambios["desaparecidas"].append(n)
    limite = (hoy - timedelta(days=GUARDAR_CERRADAS)).isoformat()
    for n in [n for n, e in reg.items() if e["estado"] != "pendiente" and e.get("fin", hoy_s) < limite]:
        del reg[n]
    return cambios


def _dias(e, hoy):
    ini = date.fromisoformat(e.get("desde") or e.get("creado") or hoy.isoformat())
    fin = date.fromisoformat(e["fin"]) if e.get("fin") else hoy
    return (fin - ini).days


def _personas(cuadrante):
    c = pd.read_csv(cuadrante, dtype=str).fillna("")
    out = {}
    for _, r in c.iterrows():
        mat = str(r.get("Matricula", "")).strip().upper()
        if mat:
            out[mat] = {"nombre": f"{r.get('Nombre(S)', '').strip()} {r.get('Apellidos(S)', '').strip()}".strip(),
                        "jde": REASIGNAR_JDE.get(j := re.sub(r"\.0$", "", str(r.get("JDE", "")).strip().upper()), j)}
    return out


ESTADOS = {"pendiente": "Sigue en recibo pendiente", "completada": "Completada",
           "borrador": "Volvió a borrador", "desaparecida": "DESAPARECIDA sin procesar"}


def tabla(reg, cuadrante, hoy):
    """DataFrame para la hoja del Excel: pendientes + cerradas de los últimos LISTAR_CERRADAS días."""
    gente = _personas(cuadrante)
    desde = (hoy - timedelta(days=LISTAR_CERRADAS)).isoformat()
    orden = {"desaparecida": 0, "pendiente": 1, "borrador": 2, "completada": 3}
    filas = []
    for n, e in reg.items():
        if e["estado"] != "pendiente" and e.get("fin", "") < desde:
            continue
        p = gente.get(e["mat"], {})
        filas.append({"Devolución": n, "Matrícula": e["mat"], "Técnico": p.get("nombre", ""),
                      "JDE": p.get("jde", ""), "Tipo": e.get("tipo", ""),
                      "Creada": date.fromisoformat(e["creado"]) if e.get("creado") else None,
                      "En recibo pendiente desde": date.fromisoformat(e["desde"]) if e.get("desde") else None,
                      "Estado": ESTADOS[e["estado"]],
                      "Fecha del cambio": date.fromisoformat(e["fin"]) if e.get("fin") else None,
                      "Días en recibo pendiente": _dias(e, hoy), "_o": orden[e["estado"]]})
    df = pd.DataFrame(filas)
    if df.empty:
        return df
    return df.sort_values(["_o", "Días en recibo pendiente"], ascending=[True, False]).drop(columns="_o")


def texto(reg, cambios, cuadrante, hoy, completas, primera):
    gente = _personas(cuadrante)

    def linea(n):
        e = reg[n]
        p = gente.get(e["mat"], {})
        creada = date.fromisoformat(e["creado"]).strftime("%d/%m/%Y") if e.get("creado") else "?"
        d = _dias(e, hoy)
        return (f"  · {n} · {e['mat']} {p.get('nombre', '')} (JE {p.get('jde', '?')}) · "
                f"creada {creada} · {d} {'día' if d == 1 else 'días'} en recibo pendiente")

    pend = [e for e in reg.values() if e["estado"] == "pendiente"]
    largas = sum(1 for e in pend if _dias(e, hoy) > LARGA)
    if primera:
        return (f"Seguimiento de recibo pendiente: primer día, se registran {len(pend)} devoluciones "
                f"({largas} con más de {LARGA} días). Desde mañana se verá cuáles pasan a completado y cuáles desaparecen.")
    comp = cambios["completadas"]
    media = round(sum(_dias(reg[n], hoy) for n in comp) / len(comp), 1) if comp else 0
    t = ["Seguimiento de recibo pendiente:"]
    if cambios["desaparecidas"]:
        t.append(f"⚠️ Desaparecidas sin pasar a completado (no procesadas): {len(cambios['desaparecidas'])}")
        t += [linea(n) for n in cambios["desaparecidas"]]
    t.append(f"Pasaron a completado: {len(comp)}" + (f" (media de {media} días en recibo pendiente)" if comp else ""))
    if cambios["borrador"]:
        t.append(f"Volvieron a borrador: {len(cambios['borrador'])}")
        t += [linea(n) for n in cambios["borrador"]]
    t.append(f"Nuevas en recibo pendiente: {len(cambios['nuevas'])}")
    t.append(f"Siguen en recibo pendiente: {len(pend)} ({largas} con más de {LARGA} días)")
    if not completas:
        t.append("Aviso: alguna lista no se descargó entera; hoy no se marca nada como desaparecido.")
    return "\n".join(t)


def hacer(rutas, filas, cuadrante, hoy):
    """Lo llama ov_devoluciones.main antes del informe por jefe.
    Devuelve (texto para el aviso, DataFrame para el Excel general, DataFrame de las desaparecidas de hoy por JE)."""
    listas = {k: leer_devoluciones(rutas[k]) for k in "DCP"}
    nombres = {"D": "Borrador", "C": "Completado", "P": "Recibo Pendiente"}
    completas = True
    if isinstance(filas, dict) and all(nombres[k] in filas for k in "DCP"):
        for k in "DCP":
            total = _total(filas[nombres[k]])
            if total is not None and total != len(listas[k]):
                print(f"[seguimiento] {nombres[k]}: {len(listas[k])} filas de {total}: no se marcan desaparecidas")
                completas = False
    reg = cargar()
    primera = not reg
    cambios = actualizar(reg, listas["D"], listas["C"], listas["P"], hoy, completas)
    guardar(reg)
    print(f"[seguimiento] " + ", ".join(f"{k}: {len(v)}" for k, v in cambios.items()))
    tab = tabla(reg, cuadrante, hoy)
    desap = tab[tab["Devolución"].isin(cambios["desaparecidas"])] if not tab.empty else tab
    if not desap.empty:
        desap = desap[["JDE", "Técnico", "Matrícula", "Devolución", "Creada", "En recibo pendiente desde",
                       "Días en recibo pendiente"]]
    return texto(reg, cambios, cuadrante, hoy, completas, primera), tab, desap
