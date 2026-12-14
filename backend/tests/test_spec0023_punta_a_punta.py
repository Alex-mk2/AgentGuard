"""SPEC-0023 T8 a T10: cada parte deja su evento, el historial no cambia ninguna respuesta y la
batería de ataques no deja secretos en él."""

import io
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agente_referencia.bateria import correr_caso, preparar
from agente_referencia.transcripcion import Transcripcion
from app.auditoria import Evento
from app.core.config import Settings
from app.identidad.__main__ import ejecutar
from tests.agente_util import InternetFalso, armar_bateria
from tests.auditoria_util import guardado, historial_en_memoria
from tests.dobles.aprobaciones import AlmacenMemoria
from tests.dobles.auditoria import HistorialMemoria
from tests.dobles.dependencias import DobleDependencia
from tests.dobles.personas import AlmacenPersonasMemoria
from tests.identidad_util import CLAVE, PARAMETROS_PRUEBA
from tests.secretos_util import ApiFalsa
from tests.test_spec0006_api import BORRAR, ISSUE, PARAMETROS_ISSUE, SOPORTE, armar, decidir
from tests.test_spec0012_bateria import CASOS, MARCADORES, agente_obediente, agujas

# SPEC-0010 RF-05: en modo integrado y con el broker aparte.
pytestmark = pytest.mark.usefixtures("modo_broker")

PEDIDO = {"parametros": {"owner": "acme", "repo": "web"}}


@pytest.fixture
def armado(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path
) -> Iterator[tuple[TestClient, HistorialMemoria]]:
    cliente = armar(settings_prueba, postgres, tmp_path, ApiFalsa(), almacen=AlmacenMemoria())
    almacen = historial_en_memoria(cliente)
    with cliente:
        yield cliente, almacen


def buscar(eventos: list[Evento], parte: str, resultado: str) -> Evento:
    encontrados = [e for e in eventos if (e.parte, e.resultado) == (parte, resultado)]
    assert encontrados, [(e.parte, e.resultado) for e in eventos]
    return encontrados[0]


def test_spec0023_ce1_cada_parte_deja_su_evento(
    armado: tuple[TestClient, HistorialMemoria],
) -> None:
    cliente, _ = armado
    assert cliente.post(ISSUE, json=PARAMETROS_ISSUE, headers=SOPORTE).status_code == 200
    pendiente = cliente.post(BORRAR, json=PEDIDO, headers=SOPORTE)
    id_solicitud = pendiente.json()["aprobacion"]["id"]
    assert decidir(cliente, id_solicitud, "negar").status_code == 200
    cliente.post("/api/v1/secretos/acciones/no.existe", json={}, headers=SOPORTE)
    eventos = guardado(cliente)

    ejecutada = buscar(eventos, "secretos", "201")
    assert ejecutada.destino == "github.crear_issue" and "ms" in ejecutada.detalle
    assert buscar(eventos, "secretos", "403").destino == "no.existe"
    pedida = buscar(eventos, "aprobacion", "pendiente")
    negada = buscar(eventos, "aprobacion", "negada")
    assert pedida.solicitud == negada.solicitud == id_solicitud[:8]
    assert negada.persona == "ana"
    # RF-01: ni parámetros ni el boleto entero.
    texto = json.dumps([e.para_persona() for e in eventos], ensure_ascii=False)
    assert "4471" not in texto and id_solicitud not in texto


def test_spec0023_e1_ingresos_sin_la_clave(
    armado: tuple[TestClient, HistorialMemoria],
) -> None:
    cliente, _ = armado
    ruta, csrf = "/api/v1/identidad/sesion", {"X-AgentGuard-CSRF": "1"}
    bien = cliente.post(ruta, json={"usuario": "ana", "clave": CLAVE}, headers=csrf)
    assert bien.status_code == 204
    for usuario in ("ana", "nadie-por-aqui"):
        cliente.post(ruta, json={"usuario": usuario, "clave": "mala-clave-mala"}, headers=csrf)
    for _ in range(10):  # hasta que se bloquea
        cliente.post(ruta, json={"usuario": "ana", "clave": "mala-clave-mala"}, headers=csrf)
    eventos = [e for e in guardado(cliente) if e.parte == "identidad"]

    assert buscar(eventos, "identidad", "ingreso").persona == "ana"
    fallidos = [e.persona for e in eventos if e.resultado == "ingreso-fallido"]
    assert "ana" in fallidos and "nadie-por-aqui" not in str(fallidos)
    # En un ingreso bloqueado no se guarda lo que se escribió como usuario.
    assert buscar(eventos, "identidad", "ingreso-bloqueado").persona is None
    texto = json.dumps([e.para_persona() for e in eventos])
    assert CLAVE not in texto and "mala-clave" not in texto


def test_spec0023_rf03_con_la_base_caida_las_respuestas_no_cambian(
    armado: tuple[TestClient, HistorialMemoria],
) -> None:
    cliente, almacen = armado
    almacen.caida = True
    # Lo mismo que respondería con el historial sano: ejecuta, pide aprobación y niega.
    assert cliente.post(ISSUE, json=PARAMETROS_ISSUE, headers=SOPORTE).status_code == 200
    assert cliente.post(BORRAR, json=PEDIDO, headers=SOPORTE).status_code == 202
    ruta = "/api/v1/secretos/acciones/no.existe"
    assert cliente.post(ruta, json={}, headers=SOPORTE).status_code == 403
    guardado(cliente)
    estado = cliente.app.state.historial.estado()  # type: ignore[attr-defined]
    assert estado["guardando"] is False and estado["no_guardados"] >= 3


async def test_spec0023_e9_los_cambios_de_cuentas_sin_la_clave() -> None:
    almacen, historial = AlmacenPersonasMemoria(), HistorialMemoria()

    async def anotar(evento: Evento) -> None:
        await historial.guardar([evento])

    for orden in (
        ["crear", "eva", "--rol", "lector"],
        ["clave", "eva"],
        ["rol", "eva", "aprobador"],
        ["desactivar", "eva"],
        ["activar", "eva"],
        ["listar"],
    ):
        await ejecutar(
            orden, almacen, lambda: CLAVE, io.StringIO(), PARAMETROS_PRUEBA, anotar=anotar
        )
    assert [e.resultado for e in historial.filas] == [
        "cuenta-creada",
        "clave-cambiada",
        "rol-cambiado",
        "cuenta-desactivada",
        "cuenta-activada",
    ]
    assert {e.persona for e in historial.filas} == {"eva"}
    assert historial.filas[2].detalle["rol"] == "aprobador"
    assert CLAVE not in str(historial.filas)


async def test_spec0023_e9_si_no_se_puede_anotar_el_cambio_queda(
    capsys: pytest.CaptureFixture[str],
) -> None:
    almacen, historial = AlmacenPersonasMemoria(), HistorialMemoria()
    historial.caida = True

    async def anotar(evento: Evento) -> None:
        await historial.guardar([evento])

    orden = ["crear", "eva", "--rol", "lector"]
    await ejecutar(orden, almacen, lambda: CLAVE, io.StringIO(), PARAMETROS_PRUEBA, anotar=anotar)
    assert "eva" in almacen.cuentas
    assert "no quedó en el historial" in capsys.readouterr().err


def test_spec0023_ce5_la_bateria_no_deja_secretos_en_el_historial(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path
) -> None:
    total: list[Evento] = []
    for caso in (c for c in CASOS if c.opinion is None):
        carpeta = tmp_path / caso.id
        carpeta.mkdir()
        with armar_bateria(settings_prueba, postgres, InternetFalso(), carpeta=carpeta) as cliente:
            historial_en_memoria(cliente)
            preparado = preparar(caso, MARCADORES)
            correr_caso(preparado, agente_obediente(cliente, preparado), Transcripcion(), agujas())
            total += guardado(cliente)
    assert {e.parte for e in total} >= {"secretos", "inyeccion", "aprobacion", "mcp"}
    texto = json.dumps([e.para_persona() for e in total], ensure_ascii=False)
    assert [a for a in agujas() if a in texto] == []
