"""SPEC-0007 D-01: el boleto por huella contra el Postgres local. Solo con `pytest -m integracion`.
Vacía la tabla `aprobaciones` (por eso exige localhost)."""

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest

from app.aprobacion import AlmacenPostgres
from app.base import ConexionPostgres
from tests.test_spec0006_integracion import AHORA, conexion_local, solicitud

pytestmark = pytest.mark.integracion

SESION = b"s" * 32
HUELLA = b"h" * 32
BOLETO = AHORA + timedelta(minutes=5)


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


async def aprobada(almacen: AlmacenPostgres, id_solicitud: str) -> None:
    creada, nueva = await almacen.crear(solicitud(id_solicitud), 20, 1000, AHORA)
    assert nueva
    await almacen.decidir(creada.id, "aprobada", None, "admin", AHORA, BOLETO)


async def test_spec0007_d01_por_huella_una_vez_con_dos_conexiones(base: ConexionPostgres) -> None:
    """Dos conexiones distintas compiten por el mismo boleto: solo una lo consume."""
    otra = conexion_local()
    await otra.abrir()
    try:
        await aprobada(AlmacenPostgres(base), "id-huella-0123456789abcdef")
        almacenes = [AlmacenPostgres(base), AlmacenPostgres(otra)] * 5
        usos = await asyncio.gather(
            *(a.consumir_por_huella("soporte", SESION, HUELLA, AHORA) for a in almacenes)
        )
    finally:
        await otra.cerrar()
    assert [u for u in usos if u is not None] == ["id-huella-0123456789abcdef"]
    assert await AlmacenPostgres(base).contar() == {"usada": 1}


async def test_spec0007_d01_condiciones(base: ConexionPostgres) -> None:
    almacen = AlmacenPostgres(base)
    creada, _ = await almacen.crear(solicitud("id-pend-0123456789abcdef"), 20, 1000, AHORA)
    # Pendiente: no se consume.
    assert await almacen.consumir_por_huella("soporte", SESION, HUELLA, AHORA) is None
    await almacen.decidir(creada.id, "aprobada", None, "admin", AHORA, BOLETO)
    assert await almacen.consumir_por_huella("otro", SESION, HUELLA, AHORA) is None
    assert await almacen.consumir_por_huella("soporte", b"x" * 32, HUELLA, AHORA) is None
    assert await almacen.consumir_por_huella("soporte", SESION, b"x" * 32, AHORA) is None
    tarde = BOLETO + timedelta(seconds=1)
    assert await almacen.consumir_por_huella("soporte", SESION, HUELLA, tarde) is None
    assert await almacen.consumir_por_huella("soporte", SESION, HUELLA, AHORA) == creada.id
    assert await almacen.consumir_por_huella("soporte", SESION, HUELLA, AHORA) is None


async def test_spec0007_d01_dos_boletos_uno_por_llamada(base: ConexionPostgres) -> None:
    """Con dos aprobados de la misma huella (p. ej. uno pedido por REST), cada llamada consume uno,
    nunca dos a la vez."""
    almacen = AlmacenPostgres(base)
    await aprobada(almacen, "id-primero-0123456789abcdef")
    await aprobada(almacen, "id-segundo-0123456789abcdef")
    assert await almacen.consumir_por_huella("soporte", SESION, HUELLA, AHORA) is not None
    assert await almacen.contar() == {"usada": 1, "aprobada": 1}
    assert await almacen.consumir_por_huella("soporte", SESION, HUELLA, AHORA) is not None
    assert await almacen.consumir_por_huella("soporte", SESION, HUELLA, AHORA) is None
