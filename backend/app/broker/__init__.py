"""El broker aparte (SPEC-0010): su propio proceso y contenedor, `python -m app.broker`.

Nadie lo importa: el proceso principal le habla por HTTP (`app.secretos` + `app.egresos`).
"""

from app.broker.despacho import Despacho
from app.broker.servicio import ConfigBroker, crear_app_broker

__all__ = ["ConfigBroker", "Despacho", "crear_app_broker"]
