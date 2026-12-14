"""SPEC-0010 P-10: las pruebas que ejecutan acciones o egreso web corren en los dos modos.

`crear_app` reemplaza a `app.main.crear_app` en esas pruebas. En modo `aparte`:
- los `AGENTGUARD_SECRETO_*` van solo al broker; el proceso principal recibe el resto y el token de
  servicio, igual que con los dos `.env` de compose;
- el broker corre en la misma prueba, montado en un `ASGITransport` (sin puertos ni red);
- la API externa simulada (`transporte_saliente`) y el DNS falso van al broker, que es quien envía.

El modo lo fija la fixture `modo_broker` (conftest), con `pytestmark = usefixtures("modo_broker")`.

SPEC-0013, la regla de oro: con `AGENTGUARD_PRUEBA_OPINION` (`limpio` o una falla de
`tests/opinion_util.FALLAS`), toda app armada aquí sin `opinion` propia lleva un modelo falso que
responde eso. `test_spec0013_regla_de_oro` corre así las pruebas de SPEC-0005 y la batería.
"""

import os
from collections.abc import Mapping, MutableMapping, Sequence
from pathlib import Path
from typing import Any, Literal

import httpx
from fastapi import FastAPI

from app.broker import ConfigBroker, Despacho, crear_app_broker
from app.core.config import Settings
from app.core.salud import Dependencia
from app.egresos import Resolutor, Transporte
from app.main import crear_app as crear_app_real
from app.opinion import SegundaOpinion
from tests.dobles.sesiones import AlmacenSesionesMemoria
from tests.opinion_util import FALLAS, ModeloFalso, opinion_de_prueba

Modo = Literal["integrado", "aparte"]
MODO: Modo = "integrado"

TOKEN_SERVICIO = "token-de-servicio-de-prueba-0123456789abcdef"  # gitleaks:allow
# SPEC-0015 P-01: el broker reparte por puerto; el canal es el 8001 (la página, el 8002).
# SPEC-0016 E9: en claro solo vale un nombre sin puntos (cambio intencional).
URL_BROKER = "http://broker-prueba:8001"
URL_CANAL = "http://testserver:8001"  # para un `TestClient` sobre el broker
URL_PAGINA = "http://localhost:8002"  # el origen de la página en las pruebas (firma_util)
PREFIJO_SECRETO = "AGENTGUARD_SECRETO_"
VARIABLE_OPINION = "AGENTGUARD_PRUEBA_OPINION"


def opinion_del_entorno() -> SegundaOpinion | None:
    """`limpio` dice limpio e inofensiva de todo; `marca_todo`, lo mismo pero le pone las tres
    marcas a cada acción por aprobar (SPEC-0022); una falla dice «inyeccion» pero falla siempre
    (si la falla se colara como respuesta, sumaría señales y lo vería alguna prueba)."""
    valor = os.environ.get(VARIABLE_OPINION)
    if not valor:
        return None
    if valor == "limpio":
        return opinion_de_prueba(ModeloFalso("limpio"))
    if valor == "marca_todo":
        marcas = dict.fromkeys(("datos_sensibles", "destructiva", "dirige"), True)
        return opinion_de_prueba(ModeloFalso("limpio", marcas=marcas))
    falla = next(f for f in FALLAS if f == valor)
    return opinion_de_prueba(ModeloFalso("inyeccion", falla=falla))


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
    aprobadores: Path | None = None,
) -> Despacho:
    config = ConfigBroker(
        secretos_config=settings.secretos_config,
        egresos_config=settings.egresos_config,
        secretos_http_local=settings.secretos_http_local,
        aprobadores_config=aprobadores,  # SPEC-0014: solo lo monta el broker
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
    if resto.get("opinion") is None:
        resto["opinion"] = opinion_del_entorno()
    # SPEC-0017: las sesiones viven en la base; las pruebas unitarias usan el doble en memoria.
    if resto.get("sesiones") is None:
        resto["sesiones"] = AlmacenSesionesMemoria()
    # SPEC-0014: `APROBADORES_CONFIG` es del broker aparte; en modo integrado no aplica (E11).
    aprobadores: Path | None = resto.pop("aprobadores", None)
    if MODO == "integrado" or settings is None:
        return crear_app_real(
            settings, dependencias, entorno, transporte_saliente, resolutor, **resto
        )
    principal, del_broker = separar(entorno or {})
    broker = app_broker(settings, del_broker, transporte_saliente, resolutor, aprobadores)
    app = crear_app_real(
        settings.model_copy(update={"secretos_broker_url": URL_BROKER}),
        dependencias,
        principal,
        # El proceso principal ya no sale a las APIs de acciones; el egreso web sí, por su salida.
        transporte_saliente,
        resolutor,
        transporte_interno=httpx.ASGITransport(app=broker),
        **resto,
    )
    # SPEC-0015: las pruebas firman en la página del broker (`URL_PAGINA`) como lo haría la persona.
    app.state.broker_aparte = broker
    return app
