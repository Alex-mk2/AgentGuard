"""SPEC-0023 T6: las rutas de consulta."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auditoria import Evento
from tests.auditoria_util import INICIO, historial_en_memoria
from tests.dobles.auditoria import HistorialMemoria
from tests.identidad_util import APROBADOR, LECTOR
from tests.secretos_util import TOKEN_SOPORTE

EVENTOS = "/api/v1/auditoria/eventos"
ESTADO = "/api/v1/auditoria/estado"


def evento(n: int, **cambios: object) -> Evento:
    base = Evento(
        cuando=INICIO + timedelta(minutes=n),
        parte="secretos",
        resultado="201",
        agente="demo",
        destino=f"accion.{n}",
        detalle={"ms": n},
    )
    return replace(base, **cambios)  # type: ignore[arg-type]


@pytest.fixture
def visto(app: FastAPI) -> Iterator[tuple[TestClient, HistorialMemoria]]:
    cliente = TestClient(app, raise_server_exceptions=False)
    almacen = historial_en_memoria(cliente)
    almacen.filas = [
        evento(1, id=1),
        evento(2, id=2, agente="otro", parte="egresos", resultado="403"),
        evento(3, id=3, solicitud="abcd1234"),
        evento(4, id=4, sesion="1a2b3c4d…", veces=2, desde=INICIO, horas_ms=(0, 1500)),
    ]
    with cliente:
        yield cliente, almacen


@pytest.mark.parametrize("ruta", [EVENTOS, f"{EVENTOS}/1/horas", ESTADO])
def test_spec0023_rf04_solo_una_persona_con_sesion(
    visto: tuple[TestClient, HistorialMemoria], ruta: str
) -> None:
    cliente, _ = visto
    assert cliente.get(ruta).status_code == 401
    agente = {"Authorization": f"Bearer {TOKEN_SOPORTE}"}
    assert cliente.get(ruta, headers=agente).status_code == 401
    for persona in (LECTOR, APROBADOR):
        assert cliente.get(ruta, headers=persona).status_code == 200


def ids(cliente: TestClient, **filtros: object) -> list[int]:
    respuesta = cliente.get(EVENTOS, params=filtros, headers=LECTOR)
    assert respuesta.status_code == 200, respuesta.text
    return [e["id"] for e in respuesta.json()["eventos"]]


def test_spec0023_e5_e6_e7_orden_filtros_y_paginas(
    visto: tuple[TestClient, HistorialMemoria],
) -> None:
    cliente, _ = visto
    assert ids(cliente) == [4, 3, 2, 1]
    assert ids(cliente, agente="otro") == [2]
    assert ids(cliente, parte="egresos", resultado="403") == [2]
    assert ids(cliente, solicitud="abcd1234") == [3]
    assert ids(cliente, sesion="1a2b3c4d…") == [4]
    desde = (INICIO + timedelta(minutes=2)).isoformat()
    hasta = (INICIO + timedelta(minutes=3)).replace(tzinfo=None).isoformat()  # sin zona: UTC
    assert ids(cliente, desde=desde, hasta=hasta) == [3, 2]
    assert ids(cliente, agente="nadie") == []

    primera = cliente.get(EVENTOS, params={"limite": 3}, headers=LECTOR).json()
    assert [e["id"] for e in primera["eventos"]] == [4, 3, 2] and primera["siguiente"] == 2
    segunda = cliente.get(
        EVENTOS, params={"limite": 3, "antes": primera["siguiente"]}, headers=LECTOR
    ).json()
    assert [e["id"] for e in segunda["eventos"]] == [1] and segunda["siguiente"] is None


def test_spec0023_e6b_las_horas_van_aparte(visto: tuple[TestClient, HistorialMemoria]) -> None:
    cliente, _ = visto
    fila = cliente.get(EVENTOS, headers=LECTOR).json()["eventos"][0]
    assert fila["veces"] == 2 and "horas" not in fila and "horas_ms" not in fila
    horas = cliente.get(f"{EVENTOS}/4/horas", headers=LECTOR).json()
    assert horas == {
        "horas": [INICIO.isoformat(), (INICIO + timedelta(seconds=1.5)).isoformat()],
        "veces": 2,
    }
    assert cliente.get(f"{EVENTOS}/99/horas", headers=LECTOR).status_code == 404


def test_spec0023_e8_no_hay_como_escribir_ni_borrar(
    visto: tuple[TestClient, HistorialMemoria],
) -> None:
    cliente, almacen = visto
    for metodo in ("POST", "PUT", "PATCH", "DELETE"):
        for ruta in (EVENTOS, f"{EVENTOS}/1/horas", f"{EVENTOS}/1"):
            respuesta = cliente.request(metodo, ruta, headers=APROBADOR)
            assert respuesta.status_code in (404, 405)
    assert len(almacen.filas) == 4


def test_spec0023_limites_y_base_caida(visto: tuple[TestClient, HistorialMemoria]) -> None:
    cliente, almacen = visto
    for malo in ({"limite": 101}, {"antes": 0}, {"agente": "x" * 300}, {"desde": "ayer"}):
        assert cliente.get(EVENTOS, params=malo, headers=LECTOR).status_code == 422
    almacen.caida = True
    assert cliente.get(EVENTOS, headers=LECTOR).status_code == 503
    assert cliente.get(f"{EVENTOS}/1/horas", headers=LECTOR).status_code == 503
    estado = cliente.get(ESTADO, headers=LECTOR)
    assert estado.status_code == 200 and estado.json()["retencion_dias"] == 90
