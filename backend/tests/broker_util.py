"""SPEC-0010 P-10: las pruebas que ejecutan acciones o egreso web corren en los dos modos.

`crear_app` reemplaza a `app.main.crear_app` en esas pruebas. En modo `aparte`:
- los `AGENTGUARD_SECRETO_*` van solo al broker; el proceso principal recibe el resto y el token de
  servicio, igual que con los dos `.env` de compose;
- el broker corre en la misma prueba, montado en un `ASGITransport` (sin puertos ni red);
- la API externa simulada (`transporte_saliente`) y el DNS falso van al broker, que es quien envía.

El modo lo fija la fixture `modo_broker` (conftest), con `pytestmark = usefixtures("modo_broker")`.
"""

from collections.abc import Mapping, MutableMapping, Sequence
from typing import Any, Literal

import httpx
from fastapi import FastAPI

from app.broker import ConfigBroker, crear_app_broker
from app.core.config import Settings
from app.core.salud import Dependencia
from app.egresos import Resolutor, Transporte
from app.main import crear_app as crear_app_real

Modo = Literal["integrado", "aparte"]
MODO: Modo = "integrado"

TOKEN_SERVICIO = "token-de-servicio-de-prueba-0123456789abcdef"  # gitleaks:allow
URL_BROKER = "http://broker.prueba"
PREFIJO_SECRETO = "AGENTGUARD_SECRETO_"


def separar(entorno: Mapping[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """(entorno del proceso principal, entorno del broker)."""
    principal = {k: v for k, v in entorno.items() if not k.startswith(PREFIJO_SECRETO)}
    broker = {k: v for k, v in entorno.items() if k.startswith(PREFIJO_SECRETO)}
    principal["AGENTGUARD_BROKER_TOKEN"] = TOKEN_SERVICIO
    broker["AGENTGUARD_BROKER_TOKEN"] = TOKEN_SERVICIO
    return principal, broker


def app_broker(
    settings: Settings,
    entorno: Mapping[str, str],
    transporte_saliente: Transporte | None = None,
    resolutor: Resolutor | None = None,
) -> FastAPI:
    config = ConfigBroker(
        secretos_config=settings.secretos_config,
        egresos_config=settings.egresos_config,
        secretos_http_local=settings.secretos_http_local,
    )
    return crear_app_broker(config, dict(entorno), transporte_saliente, resolutor)


def crear_app(
    settings: Settings | None = None,
    dependencias: Sequence[Dependencia] | None = None,
    entorno: Mapping[str, str] | MutableMapping[str, str] | None = None,
    transporte_saliente: Transporte | None = None,
    resolutor: Resolutor | None = None,
    **resto: Any,
) -> FastAPI:
    if MODO == "integrado" or settings is None:
        return crear_app_real(
            settings, dependencias, entorno, transporte_saliente, resolutor, **resto
        )
    principal, del_broker = separar(entorno or {})
    broker = app_broker(settings, del_broker, transporte_saliente, resolutor)
    return crear_app_real(
        settings.model_copy(update={"secretos_broker_url": URL_BROKER}),
        dependencias,
        principal,
        # El proceso principal ya no sale a las APIs de acciones; el egreso web sí, por su salida.
        transporte_saliente,
        resolutor,
        transporte_interno=httpx.ASGITransport(app=broker),
        **resto,
    )
