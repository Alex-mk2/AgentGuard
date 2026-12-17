"""SPEC-0025 E14: la sentencia que valida una sesión contra el Postgres local. Solo con
`pytest -m integracion`."""

from datetime import timedelta

import pytest

from app.identidad import AlmacenPersonasPostgres
from tests.test_spec0009_integracion import AHORA, VIGENCIA, almacen, base, cuenta

pytestmark = pytest.mark.integracion
__all__ = ["almacen", "base"]  # las fixtures de SPEC-0009


async def test_spec0025_e14_sin_renovar_no_anota_el_uso(
    almacen: AlmacenPersonasPostgres,
) -> None:
    await almacen.crear(cuenta(), AHORA)
    await almacen.abrir_sesion(b"s" * 32, "ana", AHORA, VIGENCIA)
    sola = await almacen.validar_sesion(
        b"s" * 32, AHORA + timedelta(minutes=29), VIGENCIA, renovar=False
    )
    assert sola is not None and sola.usuario == "ana"
    assert await almacen.validar_sesion(b"s" * 32, AHORA + timedelta(minutes=31), VIGENCIA) is None


async def test_spec0025_e15_renovando_sigue_vigente(almacen: AlmacenPersonasPostgres) -> None:
    await almacen.crear(cuenta(), AHORA)
    await almacen.abrir_sesion(b"s" * 32, "ana", AHORA, VIGENCIA)
    assert await almacen.validar_sesion(b"s" * 32, AHORA + timedelta(minutes=29), VIGENCIA)
    assert await almacen.validar_sesion(b"s" * 32, AHORA + timedelta(minutes=31), VIGENCIA)
