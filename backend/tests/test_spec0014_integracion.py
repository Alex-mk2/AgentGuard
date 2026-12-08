"""SPEC-0014 contra el Postgres local: la migración 003 y `requiere_firma` en `aprobaciones`.
Solo con `pytest -m integracion`. Vacía `aprobaciones` y `personas`: exige localhost."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr

from app.aprobacion import AlmacenPostgres, Solicitud
from app.base import ConexionPostgres
from app.core.config import Settings
from tests.conftest import url_integracion

pytestmark = pytest.mark.integracion

AHORA = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)


def conexion_local() -> ConexionPostgres:
    return ConexionPostgres(Settings(_env_file=None, database_url=SecretStr(url_integracion())))


@pytest.fixture
async def base() -> AsyncIterator[ConexionPostgres]:
    conexion = conexion_local()
    await conexion.abrir()
    await conexion.migrar()
    await conexion.execute("TRUNCATE aprobaciones")
    await conexion.execute("TRUNCATE personas CASCADE")
    try:
        yield conexion
    finally:
        await conexion.cerrar()


def solicitud(id_solicitud: str, requiere_firma: bool = True) -> Solicitud:
    return Solicitud(
        id=id_solicitud,
        agente="soporte",
        sesion=b"s" * 32,
        sesion_corta="abcdefgh…",
        destino="github.borrar_repo",
        metodo="DELETE",
        huella=id_solicitud.encode().ljust(32, b"h"),
        motivo="siempre",
        origen=None,
        estado="pendiente",
        creada=AHORA,
        vence=AHORA + timedelta(minutes=15),
        parametros={"repo": "web"},
        requiere_firma=requiere_firma,
    )


# --- la migración


async def test_spec0014_migracion_003_aplicada(base: ConexionPostgres) -> None:
    fila = await base.fetchrow(
        "SELECT count(*) AS n FROM migraciones WHERE nombre = $1", "003_firma_aprobacion.sql"
    )
    assert fila is not None and fila["n"] == 1


# --- la firma en `aprobaciones`


async def test_spec0014_requiere_firma_se_guarda(base: ConexionPostgres) -> None:
    almacen = AlmacenPostgres(base)
    creada, _ = await almacen.crear(solicitud("s" * 32), 10, 100, AHORA)
    leida = await almacen.obtener(creada.id)
    assert leida is not None and leida.requiere_firma is True


async def test_spec0014_sin_firma_por_defecto(base: ConexionPostgres) -> None:
    almacen = AlmacenPostgres(base)
    creada, _ = await almacen.crear(solicitud("n" * 32, requiere_firma=False), 10, 100, AHORA)
    assert creada.requiere_firma is False


# SPEC-0015 (cambio intencional): la firma en `aprobaciones` (guardar, `tomar_firma`, borrarla al
# vencer o cancelar) y la tabla `passkeys` se retiraron con la migración 004. La firma vive en el
# broker (`test_spec0015_anuncios.py`) y lo que queda de la base, en `test_spec0015_integracion.py`.
