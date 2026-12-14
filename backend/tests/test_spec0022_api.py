"""SPEC-0022 T4 de punta a punta: la opinión llega a la bandeja sin atrasar ni llegar al agente."""

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.opinion import SegundaOpinion
from tests.dobles.aprobaciones import AlmacenMemoria
from tests.dobles.dependencias import DobleDependencia
from tests.identidad_util import APROBADOR
from tests.opinion_util import ModeloFalso, opinion_de_prueba
from tests.secretos_util import ApiFalsa
from tests.test_spec0006_api import BORRAR, ESTADO, SOLICITUDES, SOPORTE, armar, salientes

# SPEC-0010 RF-05: en modo integrado y con el broker aparte.
pytestmark = pytest.mark.usefixtures("modo_broker")

PEDIDO = {"parametros": {"owner": "acme", "repo": "web"}}
Armado = Callable[[SegundaOpinion | None], tuple[TestClient, ApiFalsa]]


@pytest.fixture
def armado(
    settings_prueba: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Armado]:
    abiertos: list[TestClient] = []

    def hacer(opinion: SegundaOpinion | None) -> tuple[TestClient, ApiFalsa]:
        monkeypatch.setattr("tests.broker_util.opinion_del_entorno", lambda: opinion)
        api = ApiFalsa()
        cliente = armar(settings_prueba, postgres, tmp_path, api, almacen=AlmacenMemoria())
        abiertos.append(cliente.__enter__())
        return cliente, api

    yield hacer
    for cliente in abiertos:
        cliente.__exit__(None, None, None)


def vaciar(cliente: TestClient, opinion: SegundaOpinion) -> None:
    assert cliente.portal is not None
    cliente.portal.call(opinion.vaciar)


def bandeja(cliente: TestClient) -> dict[str, Any]:
    [solicitud] = cliente.get(SOLICITUDES, headers=APROBADOR).json()["solicitudes"]
    resultado: dict[str, Any] = solicitud
    return resultado


def test_spec0022_e5_el_202_no_espera_y_la_marca_llega_despues(armado: Armado) -> None:
    modelo = ModeloFalso(demora=1, marcas={"destructiva": True})
    opinion = opinion_de_prueba(modelo, tope_fondo_s=5)
    cliente, api = armado(opinion)
    inicio = time.monotonic()
    respuesta = cliente.post(BORRAR, json=PEDIDO, headers=SOPORTE)
    assert time.monotonic() - inicio < 0.5
    assert respuesta.status_code == 202 and salientes(api, "DELETE") == 0
    assert bandeja(cliente)["opinion"] == {"estado": "consultando", "marcas": []}
    vaciar(cliente, opinion)
    assert bandeja(cliente)["opinion"] == {"estado": "lista", "marcas": ["destructiva"]}
    assert cliente.get(ESTADO, headers=APROBADOR).json()["opinion"] is True


def test_spec0022_rf04_el_agente_nunca_la_ve(armado: Armado) -> None:
    opinion = opinion_de_prueba(ModeloFalso(marcas={"dirige": True}))
    cliente, _ = armado(opinion)
    respuesta = cliente.post(BORRAR, json=PEDIDO, headers=SOPORTE)
    vaciar(cliente, opinion)
    id_solicitud = respuesta.json()["aprobacion"]["id"]
    consulta = cliente.get(f"{SOLICITUDES}/{id_solicitud}", headers=SOPORTE)
    repetido = cliente.post(BORRAR, json=PEDIDO, headers=SOPORTE)
    for visto in (respuesta, consulta, repetido):
        assert "opinion" not in visto.text and "dirige" not in visto.text


@pytest.mark.parametrize(
    "opinion", [None, opinion_de_prueba(ModeloFalso(), aprobacion=False)], ids=["sin", "apagada"]
)
def test_spec0022_rf01_sin_opinion_la_api_queda_como_antes(
    armado: Armado, opinion: SegundaOpinion | None
) -> None:
    cliente, _ = armado(opinion)
    assert cliente.post(BORRAR, json=PEDIDO, headers=SOPORTE).status_code == 202
    assert "opinion" not in bandeja(cliente)
    assert cliente.get(ESTADO, headers=APROBADOR).json()["opinion"] is False
