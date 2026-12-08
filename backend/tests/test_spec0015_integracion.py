"""SPEC-0015 contra el Postgres local: la migración 004 (modelo de datos del plan) y el almacén de
aprobaciones sin `firma`. Solo con `pytest -m integracion`. Vacía `aprobaciones`: exige
localhost."""

from collections.abc import AsyncIterator
from datetime import timedelta

import pytest

from app.aprobacion import AlmacenPostgres
from app.base import ConexionPostgres
from tests.test_spec0014_integracion import AHORA, conexion_local, solicitud

pytestmark = pytest.mark.integracion


@pytest.fixture
async def base() -> AsyncIterator[ConexionPostgres]:
    conexion = conexion_local()
    await conexion.abrir()
    await conexion.migrar()
    await conexion.execute("TRUNCATE aprobaciones")
    try:
        yield conexion
    finally:
        await conexion.cerrar()


async def test_spec0015_migracion_004_aplicada(base: ConexionPostgres) -> None:
    """Aplicada después de 003: la columna `firma` y la tabla `passkeys` ya no existen;
    `requiere_firma` se queda."""
    nombres = [
        fila["nombre"]
        for fila in await base.fetch("SELECT nombre FROM migraciones ORDER BY nombre")
    ]
    assert nombres.index("004_firma_en_el_broker.sql") > nombres.index("003_firma_aprobacion.sql")
    columnas = {
        fila["column_name"]
        for fila in await base.fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'aprobaciones'"
        )
    }
    assert "firma" not in columnas and "requiere_firma" in columnas
    tabla = await base.fetchrow("SELECT to_regclass('passkeys') AS tabla")
    assert tabla is not None and tabla["tabla"] is None


async def test_spec0015_crear_decidir_y_consumir_sin_firma(base: ConexionPostgres) -> None:
    """P-06: el almacén ya no guarda ni entrega firmas; el boleto sigue valiendo una vez."""
    almacen = AlmacenPostgres(base)
    creada, nueva = await almacen.crear(solicitud("s" * 32), 10, 100, AHORA)
    assert nueva and creada.requiere_firma
    decidida = await almacen.decidir(
        creada.id, "aprobada", None, "ana", AHORA, AHORA + timedelta(minutes=5)
    )
    assert decidida is not None and decidida.estado == "aprobada"
    assert decidida.decidida_por == "ana" and decidida.parametros is None
    assert await almacen.consumir(creada.id, "soporte", creada.sesion, creada.huella, AHORA)
    assert not await almacen.consumir(creada.id, "soporte", creada.sesion, creada.huella, AHORA)
    leida = await almacen.obtener(creada.id)
    assert leida is not None and leida.estado == "usada" and leida.requiere_firma


async def test_spec0015_vencer_y_cancelar_sin_firma(base: ConexionPostgres) -> None:
    almacen = AlmacenPostgres(base)
    creada, _ = await almacen.crear(solicitud("v" * 32), 10, 100, AHORA)
    await almacen.decidir(creada.id, "aprobada", None, "ana", AHORA, AHORA + timedelta(minutes=5))
    assert await almacen.vencer(AHORA + timedelta(minutes=6)) == 1
    otra, _ = await almacen.crear(solicitud("c" * 32), 10, 100, AHORA)
    assert await almacen.cancelar_sesion(otra.sesion) == 1
    leida = await almacen.obtener(otra.id)
    assert leida is not None and leida.estado == "cancelada"
