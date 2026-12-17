"""SPEC-0025 P-1: las consultas que el dashboard hace solo no renuevan la sesión (E14, E15, RF-06).
Almacén en memoria y reloj falso: nadie espera."""

from collections.abc import Iterator
from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.identidad import CABECERA_CSRF, COOKIE, Identidad
from app.main import crear_app
from tests.dobles.dependencias import DobleDependencia
from tests.dobles.personas import AlmacenPersonasMemoria
from tests.identidad_util import CLAVE, INICIO, cookie_de, crear_cuenta, identidad_de_prueba
from tests.secretos_util import entorno

AUTOMATICA = {"X-AgentGuard-Automatica": "1"}
YO = "/api/v1/identidad/yo"
# Las rutas que el dashboard consulta solo: el contador del menú y la bandeja.
SOLAS = [
    "/api/v1/aprobacion/estado",
    "/api/v1/aprobacion/solicitudes",
    "/api/v1/secretos/estado",
]


class Reloj:
    def __init__(self) -> None:
        self.ahora = INICIO

    def avanzar(self, minutos: int) -> None:
        self.ahora += timedelta(minutes=minutos)

    def __call__(self) -> datetime:
        return self.ahora


@pytest.fixture
def reloj() -> Reloj:
    return Reloj()


@pytest.fixture
def almacen() -> AlmacenPersonasMemoria:
    almacen = AlmacenPersonasMemoria()
    crear_cuenta(almacen, "ana", "aprobador")
    crear_cuenta(almacen, "luis", "lector")
    return almacen


@pytest.fixture
def identidad(almacen: AlmacenPersonasMemoria, reloj: Reloj) -> Identidad:
    return identidad_de_prueba(almacen, sembrar=False, reloj=reloj)


@pytest.fixture
def app(settings_prueba: Settings, postgres: DobleDependencia, identidad: Identidad) -> FastAPI:
    return crear_app(settings_prueba, [postgres], entorno=entorno(), identidad=identidad)


@pytest.fixture
def cliente(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, base_url="https://testserver", raise_server_exceptions=False) as c:
        yield c


def cabeceras(cookie: str, **extra: str) -> dict[str, str]:
    return {"Cookie": f"{COOKIE}={cookie}", **extra}


async def test_spec0025_e14_sin_renovar_vence_aunque_se_consulte(
    identidad: Identidad, reloj: Reloj
) -> None:
    cookie = await identidad.ingresar("ana", CLAVE, "10.0.0.1")
    reloj.avanzar(29)
    assert await identidad.persona(cookie, renovar=False) is not None  # responde igual
    reloj.avanzar(2)
    assert await identidad.persona(cookie, renovar=False) is None


@pytest.mark.parametrize("ruta", SOLAS)
def test_spec0025_e14_la_ruta_no_renueva(
    cliente: TestClient, almacen: AlmacenPersonasMemoria, reloj: Reloj, ruta: str
) -> None:
    cookie = cookie_de(almacen, "ana", reloj.ahora)
    for _ in range(5):  # cada 6 min, como si la pestaña quedara abierta
        reloj.avanzar(6)
        cliente.get(ruta, headers=cabeceras(cookie, **AUTOMATICA))
    # 30 min sin que la persona haga nada: la sesión venció.
    assert cliente.get(YO, headers=cabeceras(cookie)).status_code == 401


@pytest.mark.parametrize("ruta", SOLAS)
def test_spec0025_e15_sin_la_marca_renueva(
    cliente: TestClient, almacen: AlmacenPersonasMemoria, reloj: Reloj, ruta: str
) -> None:
    cookie = cookie_de(almacen, "ana", reloj.ahora)
    reloj.avanzar(29)
    assert cliente.get(ruta, headers=cabeceras(cookie)).status_code != 401
    reloj.avanzar(29)
    assert cliente.get(YO, headers=cabeceras(cookie)).status_code == 200


@pytest.mark.parametrize("valor", ["", "0", "true", "si", "1, 1"])
def test_spec0025_e14_otro_valor_es_una_consulta_normal(
    cliente: TestClient, almacen: AlmacenPersonasMemoria, reloj: Reloj, valor: str
) -> None:
    cookie = cookie_de(almacen, "ana", reloj.ahora)
    reloj.avanzar(29)
    cliente.get(YO, headers=cabeceras(cookie, **{"X-AgentGuard-Automatica": valor}))
    reloj.avanzar(29)
    assert cliente.get(YO, headers=cabeceras(cookie)).status_code == 200


def test_spec0025_rf06_la_marca_no_revive_una_sesion_vencida(
    cliente: TestClient, almacen: AlmacenPersonasMemoria, reloj: Reloj
) -> None:
    cookie = cookie_de(almacen, "ana", reloj.ahora)
    reloj.avanzar(31)
    assert cliente.get(YO, headers=cabeceras(cookie, **AUTOMATICA)).status_code == 401
    assert cliente.get(YO, headers=cabeceras(cookie)).status_code == 401


@pytest.mark.parametrize(
    ("usuario", "extra"),
    [("luis", {CABECERA_CSRF: "1"}), ("ana", {})],
    ids=["lector-no-decide", "sin-csrf"],
)
def test_spec0025_rf06_la_marca_no_salta_el_rol_ni_el_csrf(
    cliente: TestClient,
    almacen: AlmacenPersonasMemoria,
    reloj: Reloj,
    usuario: str,
    extra: dict[str, str],
) -> None:
    cookie = cookie_de(almacen, usuario, reloj.ahora)
    respuesta = cliente.post(
        "/api/v1/aprobacion/solicitudes/x/decision",
        json={"decision": "aprobar"},
        headers=cabeceras(cookie, **AUTOMATICA, **extra),
    )
    assert respuesta.status_code == 403
