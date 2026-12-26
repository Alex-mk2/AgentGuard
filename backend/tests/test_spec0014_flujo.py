"""SPEC-0014 de punta a punta (E1, E4, E11, E12, P-05): lo que sigue igual con SPEC-0015.

Corre en los dos modos (SPEC-0010 RF-05). En modo aparte el broker tiene `APROBADORES_CONFIG` y
exige la firma; en modo integrado no hay otro proceso que verifique y todo sigue como en SPEC-0006
(E11).

SPEC-0015 (cambio intencional): la firma ya no se hace en el dashboard. Se retiraron de aquí el
desafío del dashboard (`/desafio`), la firma en la decisión (P-04: `falta_firma`, `firma_*`), las
passkeys de la base (`ClavesFalsas`) y los recorridos REST y MCP con esa firma. Los recorridos con
la firma en la página del broker, aprobar sin firma o con otro firmante, y una `firma` en la
decisión (`422`) están en `test_spec0015_flujo.py`.
"""

import asyncio
import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.secretos.ejecutor import BrokerNoDisponible
from tests.broker_util import crear_app
from tests.dobles.aprobaciones import AlmacenMemoria
from tests.dobles.dependencias import DobleDependencia
from tests.egresos_util import ResolutorFalso, escribir_egresos
from tests.firma_util import Autenticador, escribir_configuracion
from tests.identidad_util import APROBADOR, identidad_de_prueba
from tests.secretos_util import TOKEN_SOPORTE, ApiFalsa, entorno, escribir
from tests.test_spec0006_api import configuracion

pytestmark = pytest.mark.usefixtures("modo_broker")

SOPORTE = {"Authorization": f"Bearer {TOKEN_SOPORTE}"}
SESION = "X-AgentGuard-Sesion"
APROBACION = "X-AgentGuard-Aprobacion"
BORRAR = "/api/v1/secretos/acciones/github.borrar_repo"
SOLICITUDES = "/api/v1/aprobacion/solicitudes"
PARAMETROS = {"owner": "acme", "repo": "web"}


@pytest.fixture(scope="module")
def ana() -> Autenticador:
    """La passkey de `ana`, la aprobadora de `identidad_de_prueba()`."""
    return Autenticador(-7, usuario="ana")


@pytest.fixture
def api() -> ApiFalsa:
    return ApiFalsa()


@pytest.fixture
def almacen() -> AlmacenMemoria:
    return AlmacenMemoria()


def armar(
    settings: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    api: ApiFalsa,
    almacen: AlmacenMemoria,
    aprobadores: Path | None,
) -> TestClient:
    cambios: dict[str, Any] = {
        "secretos_config": escribir(tmp_path, configuracion()),
        "egresos_config": escribir_egresos(tmp_path),
    }
    app = crear_app(
        settings.model_copy(update=cambios),
        [postgres],
        entorno=entorno(),
        transporte_saliente=api.transporte,
        resolutor=ResolutorFalso(),
        aprobaciones=almacen,
        identidad=identidad_de_prueba(),
        aprobadores=aprobadores,
    )
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def cliente(
    settings_prueba: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    api: ApiFalsa,
    almacen: AlmacenMemoria,
    ana: Autenticador,
    caplog: pytest.LogCaptureFixture,
) -> Iterator[TestClient]:
    caplog.set_level(logging.DEBUG)
    aprobadores = escribir_configuracion(tmp_path, ana)
    with armar(settings_prueba, postgres, tmp_path, api, almacen, aprobadores) as cliente:
        yield cliente


def _aparte(modo_broker: str) -> bool:
    return modo_broker == "aparte"


def abrir(cliente: TestClient) -> dict[str, str]:
    respuesta = cliente.post("/api/v1/inyeccion/sesiones", headers=SOPORTE)
    assert respuesta.status_code == 201, respuesta.text
    return {**SOPORTE, SESION: respuesta.json()["sesion"]}


def pedir_borrar(cliente: TestClient, sesion: dict[str, str], boleto: str | None = None) -> Any:
    cabeceras = sesion if boleto is None else {**sesion, APROBACION: boleto}
    return cliente.post(BORRAR, json={"parametros": PARAMETROS}, headers=cabeceras)


def pendiente(cliente: TestClient, sesion: dict[str, str]) -> str:
    respuesta = pedir_borrar(cliente, sesion)
    assert respuesta.status_code == 202, respuesta.text
    return str(respuesta.json()["aprobacion"]["id"])


def fila(cliente: TestClient, id_solicitud: str) -> dict[str, Any]:
    filas: list[dict[str, Any]] = cliente.get(SOLICITUDES, headers=APROBADOR).json()["solicitudes"]
    return next(f for f in filas if f["id"] == id_solicitud)


def decidir(cliente: TestClient, id_solicitud: str, decision: str = "aprobar") -> Any:
    cuerpo: dict[str, Any] = {"decision": decision}
    return cliente.post(f"{SOLICITUDES}/{id_solicitud}/decision", json=cuerpo, headers=APROBADOR)


def borrados(api: ApiFalsa) -> int:
    return sum(1 for p in api.recibidas if p.method == "DELETE")


def aprobador_en_el_log(caplog: pytest.LogCaptureFixture) -> str | None:
    for registro in caplog.records:
        if (
            registro.name == "agentguard.broker.auditoria"
            and '"aprobador"' in registro.getMessage()
        ):
            valor: str = json.loads(registro.getMessage())["aprobador"]
            return valor
    return None


# --- E1: el principal comprometido


def test_spec0014_e1_principal_comprometido(
    cliente: TestClient, api: ApiFalsa, almacen: AlmacenMemoria, modo_broker: str
) -> None:
    """La base dice «aprobada» y el boleto es válido, pero nadie firmó (lo escribió un proceso
    principal comprometido). En modo aparte el broker no ejecuta."""
    if not _aparte(modo_broker):
        pytest.skip("en modo integrado no hay otro proceso que verifique (E11)")
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    solicitud = almacen.filas[id_solicitud]
    asyncio.run(
        almacen.decidir(
            id_solicitud, "aprobada", None, "intruso", solicitud.creada, solicitud.vence
        )
    )
    respuesta = pedir_borrar(cliente, sesion, id_solicitud)
    assert respuesta.status_code == 403
    assert respuesta.json() == {"detail": "Aprobación no válida para esta acción"}
    assert borrados(api) == 0


# --- E4, P-05: cuándo nace pidiendo firma


def test_spec0014_e4_sin_aprobadores_no_pide_firma(
    settings_prueba: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    api: ApiFalsa,
    almacen: AlmacenMemoria,
) -> None:
    with armar(settings_prueba, postgres, tmp_path, api, almacen, None) as cliente:
        sesion = abrir(cliente)
        id_solicitud = pendiente(cliente, sesion)
        assert fila(cliente, id_solicitud)["requiere_firma"] is False
        assert decidir(cliente, id_solicitud).status_code == 200
        assert pedir_borrar(cliente, sesion, id_solicitud).status_code == 200
        estado = cliente.get("/api/v1/secretos/estado", headers=APROBADOR).json()
    assert borrados(api) == 1
    aprobacion = estado["aprobacion"]
    assert aprobacion is None or aprobacion["verificada"] is False


def test_spec0014_p05_broker_sin_respuesta_pide_firma(
    cliente: TestClient, modo_broker: str
) -> None:
    """Si el principal no sabe si el broker verifica, la solicitud pide firma (lado seguro)."""
    if not _aparte(modo_broker):
        pytest.skip("en integrado nunca pide firma")
    broker = cliente.app.state.broker  # type: ignore[attr-defined]

    async def sin_respuesta() -> None:
        raise BrokerNoDisponible()

    broker.ejecutor.verificacion = sin_respuesta
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    assert fila(cliente, id_solicitud)["requiere_firma"] is True
    # SPEC-0015 (cambio intencional): ya no hay desafío en el dashboard. Nadie firmó en la página
    # del broker: aprobar da 409 y la acción no se ejecuta.
    aprobar = decidir(cliente, id_solicitud)
    assert aprobar.status_code == 409 and aprobar.json()["tipo"] == "sin_firma"


# --- E12: estado


def test_spec0014_e12_estado_del_broker(
    cliente: TestClient, ana: Autenticador, modo_broker: str
) -> None:
    aprobacion = cliente.get("/api/v1/secretos/estado", headers=APROBADOR).json()["aprobacion"]
    if not _aparte(modo_broker):
        assert aprobacion is None
        return
    assert aprobacion["verificada"] is True
    assert aprobacion["credenciales"] == [ana.id]
    assert aprobacion["acciones_siempre"] == ["github.borrar_repo"]
    assert ana.credencial()["clave_publica"] not in json.dumps(aprobacion)
