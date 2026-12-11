"""SPEC-0017 de punta a punta contra el Postgres local: dos arranques de la aplicación completa
comparten la base. Solo con `pytest -m integracion`. Vacía `sesiones_contencion` y `aprobaciones`
(por eso exige localhost)."""

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.base import ConexionPostgres
from app.core.config import Settings
from app.main import crear_app
from tests.conftest import url_integracion
from tests.egresos_util import ResolutorFalso, escribir_egresos
from tests.identidad_util import identidad_de_prueba
from tests.mcp_util import ClienteMcp, cuerpo, metadatos
from tests.secretos_util import ApiFalsa, entorno, escribir
from tests.test_spec0006_api import (
    ADMIN,
    ECO,
    ISSUE,
    PARAMETROS_ISSUE,
    SESION,
    SESIONES,
    SIGILOSA,
    SOLICITUDES,
    SOPORTE,
    abrir,
    configuracion,
    salientes,
)
from tests.test_spec0006_integracion import conexion_local

pytestmark = pytest.mark.integracion


@pytest.fixture
async def base() -> AsyncIterator[ConexionPostgres]:
    conexion = conexion_local()
    await conexion.abrir()
    await conexion.migrar()
    await conexion.execute("TRUNCATE sesiones_contencion")
    await conexion.execute("TRUNCATE aprobaciones")
    try:
        yield conexion
    finally:
        await conexion.cerrar()


@pytest.fixture
def api() -> ApiFalsa:
    return ApiFalsa()


class Arranques:
    """Cada `arrancar()` es un proceso nuevo: app y conexiones nuevas, la misma base."""

    def __init__(self, settings: Settings, tmp_path: Path, api: ApiFalsa) -> None:
        self.ajustes = settings.model_copy(
            update={
                "database_url": SecretStr(url_integracion()),
                "secretos_config": escribir(tmp_path, configuracion()),
                "egresos_config": escribir_egresos(tmp_path),
            }
        )
        self.api = api

    def arrancar(self) -> TestClient:
        # Modo integrado y sin dobles de almacén: aprobaciones y sesiones van a Postgres.
        app = crear_app(
            self.ajustes,
            entorno=entorno(),
            transporte_saliente=self.api.transporte,
            resolutor=ResolutorFalso(),
            identidad=identidad_de_prueba(),
        )
        return TestClient(app, raise_server_exceptions=False)

    def respuesta_no_confiable(self) -> None:
        self.api.manejador = lambda _: httpx.Response(200, text=SIGILOSA)


@pytest.fixture
def arranques(
    settings_prueba: Settings, tmp_path: Path, api: ApiFalsa, base: ConexionPostgres
) -> Arranques:
    return Arranques(settings_prueba, tmp_path, api)


async def test_spec0017_ce1_un_reinicio_no_devuelve_las_acciones_con_efecto(
    arranques: Arranques, base: ConexionPostgres
) -> None:
    consulta = {"parametros": {"q": "pedido 17"}}
    with arranques.arrancar() as antes:
        arranques.respuesta_no_confiable()
        explicita = abrir(antes)
        mcp = ClienteMcp(antes)
        for cabeceras in (SOPORTE, explicita):  # la implícita y la explícita
            assert antes.post(ECO, json=consulta, headers=cabeceras).status_code == 200
        assert mcp.llamar("eco__query", {"q": "pedido 17"})["isError"] is False
        pendiente = antes.post(ISSUE, json=PARAMETROS_ISSUE, headers=explicita)
        assert pendiente.status_code == 202
        id_pendiente = pendiente.json()["aprobacion"]["id"]

    # La base guarda la marca, no el id de la sesión (RF-02).
    filas = await base.fetch(
        "SELECT clave, corta, implicita, contaminada_desde FROM sesiones_contencion"
    )
    assert len(filas) == 3 and all(f["contaminada_desde"] is not None for f in filas)
    assert explicita[SESION].encode() not in b"".join(bytes(f["clave"]) for f in filas)

    with arranques.arrancar() as despues:  # el reinicio
        for cabeceras in (SOPORTE, explicita):
            otra = despues.post(ISSUE, json=PARAMETROS_ISSUE, headers=cabeceras)
            assert otra.status_code == 202, otra.text
        mcp.cliente = despues
        resultado = mcp.llamar("github__crear_issue", PARAMETROS_ISSUE["parametros"])
        assert "pendiente de aprobación" in cuerpo(resultado)
        assert metadatos(resultado)["aprobacion"]["estado"] == "pendiente"
        assert salientes(arranques.api) == 0  # nada con efecto salió en todo el recorrido
        # La solicitud pedida antes del reinicio sigue en la bandeja.
        bandeja = despues.get(SOLICITUDES, headers=ADMIN).json()["solicitudes"]
        assert id_pendiente in {s["id"] for s in bandeja}

        # E9: quien opera cierra la implícita y esa sí vuelve limpia; la explícita sigue contenida.
        assert despues.delete(f"{SESIONES}/implicita:soporte", headers=ADMIN).status_code == 204
        limpia = despues.post(ISSUE, json=PARAMETROS_ISSUE, headers=SOPORTE)
        assert limpia.status_code == 200, limpia.text
        assert salientes(arranques.api) == 1
        assert despues.post(ISSUE, json=PARAMETROS_ISSUE, headers=explicita).status_code == 202

        # E5: cerrar la explícita la quita de la base y cancela su solicitud.
        assert despues.delete(f"{SESIONES}/{explicita[SESION]}", headers=SOPORTE).status_code == 204
        assert despues.post(ISSUE, json=PARAMETROS_ISSUE, headers=explicita).status_code == 409
