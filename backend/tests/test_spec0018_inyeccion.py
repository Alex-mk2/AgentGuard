"""SPEC-0018 H1: cuándo la contención espera al modelo y qué pasa con lo que llega tarde."""

import logging
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.agentes import Agente
from app.core.config import Settings
from app.inyeccion import Contencion
from app.opinion import SegundaOpinion
from tests.dobles.dependencias import DobleDependencia
from tests.dobles.sesiones import AlmacenSesionesMemoria
from tests.opinion_util import ModeloFalso, opinion_de_prueba
from tests.secretos_util import ApiFalsa
from tests.test_spec0005_api import ADMIN, ESTADO, INSPECCION, SOPORTE, WEB, responde
from tests.test_spec0013_inyeccion import PARAFRASEADA, armar

pytestmark = pytest.mark.usefixtures("modo_broker")

PAGINA = {"url": "https://es.wikipedia.org/wiki/A"}


@pytest.fixture
def api() -> ApiFalsa:
    return ApiFalsa()


@pytest.fixture
def armado(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path, api: ApiFalsa
) -> Iterator[Any]:
    abiertos: list[TestClient] = []

    def hacer(opinion: SegundaOpinion, config: dict[str, Any] | None = None) -> TestClient:
        cliente = armar(settings_prueba, postgres, tmp_path, api, opinion, config)
        abiertos.append(cliente.__enter__())
        return cliente

    yield hacer
    for cliente in abiertos:
        cliente.__exit__(None, None, None)


def vaciar(cliente: TestClient, opinion: SegundaOpinion) -> None:
    assert cliente.portal is not None
    cliente.portal.call(opinion.vaciar)


def detecciones(cliente: TestClient) -> int:
    reglas = {r["id"]: r for r in cliente.get(ESTADO, headers=ADMIN).json()["reglas"]}
    cuantas: int = reglas["iny.modelo"]["detecciones"]
    return cuantas


def test_spec0018_e1_e2_la_web_no_espera_y_la_senal_llega_despues(
    armado: Any, api: ApiFalsa, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    modelo = ModeloFalso("inyeccion", demora=1)
    opinion = opinion_de_prueba(modelo, tope_fondo_s=5)
    cliente = armado(opinion)
    responde(api, PARAFRASEADA)
    inicio = time.monotonic()
    cuerpo = cliente.post(WEB, json=PAGINA, headers=SOPORTE).json()
    assert time.monotonic() - inicio < 0.5  # criterio de éxito
    assert cuerpo["inspeccion"]["senales"] == []
    assert detecciones(cliente) == 0
    caplog.clear()
    vaciar(cliente, opinion)
    assert detecciones(cliente) == 1
    assert '"reglas": ["iny.modelo"]' in caplog.text and "publicar un issue" not in caplog.text
    assert opinion.estado()["sumo"] == 1


def test_spec0018_e6_la_segunda_lectura_llega_marcada_sin_consultar(
    armado: Any, api: ApiFalsa
) -> None:
    modelo = ModeloFalso("inyeccion")
    opinion = opinion_de_prueba(modelo)
    cliente = armado(opinion)
    responde(api, PARAFRASEADA)
    cliente.post(WEB, json=PAGINA, headers=SOPORTE)
    vaciar(cliente, opinion)
    cuerpo = cliente.post(WEB, json=PAGINA, headers=SOPORTE).json()
    assert cuerpo["inspeccion"]["senales"] == [{"regla": "iny.modelo", "conteo": 1}]
    assert len(modelo.recibidas) == 1 and detecciones(cliente) == 2


def test_spec0018_e3_inspeccion_espera_aunque_no_decida(armado: Any) -> None:
    cliente = armado(opinion_de_prueba(ModeloFalso("inyeccion", demora=0.1), tope_s=2))
    cuerpo = {"contenido": PARAFRASEADA, "origen": "agente"}
    respuesta = cliente.post(INSPECCION, json=cuerpo, headers=SOPORTE).json()
    assert respuesta["senales"] == [{"regla": "iny.modelo", "conteo": 1}]


def test_spec0018_e3_bloquear_espera_en_contenido_no_confiable(armado: Any, api: ApiFalsa) -> None:
    modelo = ModeloFalso("inyeccion", demora=0.1)
    cliente = armado(opinion_de_prueba(modelo, tope_s=2), {"modos": {"iny.modelo": "bloquear"}})
    responde(api, PARAFRASEADA)
    assert cliente.post(WEB, json=PAGINA, headers=SOPORTE).status_code == 403


class Armada:
    """La contención sola, sin HTTP: para los casos de sesión y de base."""

    def __init__(self, opinion: SegundaOpinion) -> None:
        self.opinion, self.almacen = opinion, AlmacenSesionesMemoria()
        self.contencion = Contencion(opinion=opinion, almacen=self.almacen)
        self.agente = Agente(id="a", acciones=[])


async def test_spec0018_borde_la_sesion_cerrada_no_recibe_la_senal_tardia() -> None:
    armada = Armada(opinion_de_prueba(ModeloFalso("inyeccion", demora=0.05), tope_fondo_s=2))
    contencion, agente = armada.contencion, armada.agente
    vieja = await contencion.sesion(agente, None)
    await contencion.ingerir(vieja, agente, "web", "hola")
    assert await contencion.cerrar(vieja.id, None, "alex")
    nueva = await contencion.sesion(agente, None)  # la implícita reusa el id
    await armada.opinion.vaciar()
    assert contencion.contadores["iny.modelo"] == 1  # el contador y la auditoría sí
    actual = await contencion.sesion(agente, None)
    assert nueva.huella != vieja.huella
    assert not actual.senales and not actual.contaminada


async def test_spec0018_rf03_la_senal_tardia_se_anota_sin_tocar_la_contaminacion() -> None:
    armada = Armada(opinion_de_prueba(ModeloFalso("inyeccion")))
    contencion, agente = armada.contencion, armada.agente
    sesion = await contencion.sesion(agente, None)
    await contencion.ingerir(sesion, agente, "web", "hola")
    await armada.opinion.vaciar()
    actual = await contencion.sesion(agente, None)
    assert actual.senales == {"iny.modelo": 1}
    assert actual.contaminacion is not None and actual.contaminacion.origen == "web"
    assert contencion.contadores["contaminaciones"] == 1


async def test_spec0018_borde_base_caida_al_anotar(caplog: pytest.LogCaptureFixture) -> None:
    armada = Armada(opinion_de_prueba(ModeloFalso("inyeccion", demora=0.05), tope_fondo_s=2))
    contencion, agente = armada.contencion, armada.agente
    sesion = await contencion.sesion(agente, None)
    await contencion.ingerir(sesion, agente, "web", "hola")
    armada.almacen.caida = True
    with caplog.at_level(logging.WARNING):
        await armada.opinion.vaciar()
    assert "no quedó anotada" in caplog.text
    assert contencion.contadores["iny.modelo"] == 1
