"""
Días sin trabajo en toda la empresa (Gustavo, 23/12/2026). Esos días ni la Lambda ni el Mac hacen nada
de lo programado, y la "ruta del día siguiente" salta al siguiente día de trabajo.
Añadir aquí los próximos festivos (formato AAAA-MM-DD).
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

FESTIVOS = {
    "2026-12-25", "2026-12-26", "2026-12-27",
    "2027-01-01", "2027-01-02", "2027-01-03", "2027-01-06",
}


def hoy_madrid():
    return datetime.now(ZoneInfo("Europe/Madrid")).date()


# Festivos en que algún técnico puede salir: solo el cierre de las 21:00 y el resumen de ventas (Gustavo, 23/12/2026)
CON_CIERRE = {"2026-12-26", "2027-01-02"}


def con_cierre(d=None):
    return (d or hoy_madrid()).isoformat() in CON_CIERRE


def es_festivo(d=None):
    return (d or hoy_madrid()).isoformat() in FESTIVOS


def se_trabaja(d):
    """Lunes a sábado que no sea festivo."""
    return d.weekday() != 6 and not es_festivo(d)


def proximos_dias_de_trabajo(hoy=None):
    """Días cuya ruta se carga hoy: los días de trabajo desde mañana hasta el siguiente de lunes a viernes
    (incluido). Viernes -> sábado y lunes; jueves 24/12/2026 -> lunes 28 (25-27 festivos)."""
    d, out = (hoy or hoy_madrid()) + timedelta(days=1), []
    for _ in range(30):
        if se_trabaja(d):
            out.append(d)
            if d.weekday() < 5:
                break
        d += timedelta(days=1)
    return out


if __name__ == "__main__":
    import sys
    # tarde_mac.sh: sale con 0 si hoy es festivo
    sys.exit(0 if es_festivo() else 1)
