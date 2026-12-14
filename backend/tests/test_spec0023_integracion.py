"""SPEC-0023 T1 contra el Postgres local: la migración 007 y el almacén del historial. Solo con
`pytest -m integracion`. Vacía la tabla `eventos_auditoria` (por eso exige localhost)."""

import os
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from urllib.parse import urlsplit

import pytest
from pydantic import SecretStr

from app.auditoria import AlmacenHistorialPostgres, Evento, Filtros
from app.base import ConexionPostgres
from app.core.config import Settings
from tests.auditoria_util import INICIO

pytestmark = pytest.mark.integracion


@pytest.fixture
async def almacen() -> AsyncIterator[AlmacenHistorialPostgres]:
    url = os.environ.get("INTEGRACION_DATABASE_URL", "")
    if urlsplit(url).hostname not in ("127.0.0.1", "localhost", "::1"):
        pytest.skip("sin Postgres local (INTEGRACION_DATABASE_URL)")
    base = ConexionPostgres(Settings(_env_file=None, database_url=SecretStr(url)))
    await base.abrir()
    await base.migrar()
    await base.execute("TRUNCATE eventos_auditoria RESTART IDENTITY")
    yield AlmacenHistorialPostgres(base)
    await base.cerrar()


def evento(n: int, **cambios: object) -> Evento:
    base = Evento(
        cuando=INICIO + timedelta(minutes=n),
        parte="secretos",
        resultado="201",
        agente="demo",
        destino=f"accion.{n}",
        detalle={"ms": n, "reglas": ["a", "b"], "texto": 'comillas "y" acentos: á'},
    )
    return replace(base, **cambios)  # type: ignore[arg-type]


async def test_spec0023_guardar_leer_filtrar_y_paginar(almacen: AlmacenHistorialPostgres) -> None:
    agrupada = evento(3, veces=3, desde=INICIO, horas_ms=(0, 1500, 2000), detalle={})
    await almacen.guardar([evento(1), evento(2, agente="otro", solicitud="abcd1234"), agrupada])
    await almacen.guardar([])

    filas = await almacen.listar(Filtros(), 10)
    assert [e.id for e in filas] == [3, 2, 1]
    assert filas[2] == replace(evento(1), id=1)  # ida y vuelta sin perder nada
    assert (filas[0].veces, filas[0].desde, filas[0].horas_ms) == (3, INICIO, None)
    completa = await almacen.obtener(3)
    assert completa is not None and completa.horas_ms == (0, 1500, 2000)
    assert await almacen.obtener(99) is None

    assert [e.id for e in await almacen.listar(Filtros(agente="otro"), 10)] == [2]
    assert [e.id for e in await almacen.listar(Filtros(solicitud="abcd1234"), 10)] == [2]
    medio = Filtros(desde=INICIO + timedelta(minutes=2), hasta=INICIO + timedelta(minutes=2))
    assert [e.id for e in await almacen.listar(medio, 10)] == [2]
    assert [e.id for e in await almacen.listar(Filtros(antes=3), 1)] == [2]
    # Un valor hostil es un valor: no cambia la consulta.
    assert await almacen.listar(Filtros(agente="x' OR '1'='1"), 10) == []


async def test_spec0023_purgar_por_tandas(almacen: AlmacenHistorialPostgres) -> None:
    await almacen.guardar([evento(n) for n in range(5)])
    limite = INICIO + timedelta(minutes=3)
    assert await almacen.purgar(limite, 2) == 2
    assert await almacen.purgar(limite, 2) == 1
    assert [e.destino for e in await almacen.listar(Filtros(), 10)] == ["accion.4", "accion.3"]
