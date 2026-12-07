"""Apoyo común de las pruebas: zona horaria local, actor administrador y reloj en milisegundos locales."""
from datetime import datetime

import core

TZ = core.LOCAL_TZ
ADMIN = {'role': 'admin', 'label': 'admin', 'employee': None}


def ms(day, hour=12, minute=0):
    """Milisegundos Unix de un instante de diciembre de 2026 en hora local."""
    return int(datetime(2026, 12, day, hour, minute, tzinfo=TZ).timestamp() * 1000)
