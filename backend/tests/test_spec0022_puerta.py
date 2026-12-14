"""SPEC-0022 T3: la puerta pide la opinión sin esperarla y nunca la usa para decidir."""

import json
import logging
from collections.abc import Mapping
from typing import Any

import pytest

from app.aprobacion import Motivo, Pendiente, Puerta, Solicitud
from app.aprobacion.puerta import AlResponder
from app.inyeccion import Sesion
from tests.dobles.aprobaciones import AlmacenMemoria
from tests.test_spec0006_puerta import sesion


class Opinador:
    """Guarda cada pedido; la prueba responde cuando quiere con `responder`."""

    def __init__(self, encola: bool = True, falla: bool = False) -> None:
        self.encola, self.falla = encola, falla
        self.pedidos: list[tuple[str, str, Mapping[str, Any]]] = []
        self.respuestas: list[AlResponder] = []

    def __call__(
        self, metodo: str, destino: str, parametros: Mapping[str, Any], al_responder: AlResponder
    ) -> bool:
        if self.falla:
            raise RuntimeError("parámetros secretos en el mensaje")
        self.pedidos.append((metodo, destino, parametros))
        self.respuestas.append(al_responder)
        return self.encola

    async def responder(self, marcas: tuple[str, ...] | None) -> None:
        await self.respuestas[-1](marcas)


async def pedir(puerta: Puerta, sesion_: Sesion | None = None) -> Solicitud:
    with pytest.raises(Pendiente) as pendiente:
        await puerta.exigir(
            "soporte",
            sesion_ or sesion(),
            "github.borrar_repo",
            "DELETE",
            {"accion": "github.borrar_repo"},
            {"repo": "web​"},
            Motivo("siempre"),
            None,
        )
    return pendiente.value.solicitud


async def vista(puerta: Puerta) -> dict[str, Any]:
    [solicitud] = await puerta.listar()
    return solicitud.para_aprobador()


def armar(opinador: Opinador | None) -> tuple[Puerta, AlmacenMemoria]:
    almacen = AlmacenMemoria()
    puerta = Puerta(almacen)
    puerta.opinador = opinador
    return puerta, almacen


async def test_spec0022_e1_e4_consultando_y_despues_las_marcas() -> None:
    opinador = Opinador()
    puerta, _ = armar(opinador)
    await pedir(puerta)
    # RF-03: lo que ve el modelo es lo que ve quien aprueba (sin invisibles).
    assert opinador.pedidos == [("DELETE", "github.borrar_repo", {"repo": "web"})]
    assert (await vista(puerta))["opinion"] == {"estado": "consultando", "marcas": []}
    await opinador.responder(("destructiva",))
    assert (await vista(puerta))["opinion"] == {"estado": "lista", "marcas": ["destructiva"]}


async def test_spec0022_e4_sin_respuesta_valida_es_sin_opinion() -> None:
    opinador = Opinador()
    puerta, _ = armar(opinador)
    await pedir(puerta)
    await opinador.responder(None)
    assert (await vista(puerta))["opinion"]["estado"] == "sin_opinion"


@pytest.mark.parametrize("opinador", [Opinador(encola=False), Opinador(falla=True)])
async def test_spec0022_rf06_cola_llena_o_fallo_no_afectan_a_la_solicitud(
    opinador: Opinador, caplog: pytest.LogCaptureFixture
) -> None:
    puerta, _ = armar(opinador)
    assert (await pedir(puerta)).estado == "pendiente"
    assert (await vista(puerta))["opinion"]["estado"] == "sin_opinion"
    assert "secretos" not in caplog.text


async def test_spec0022_la_repetida_no_vuelve_a_consultar() -> None:
    opinador = Opinador()
    puerta, _ = armar(opinador)
    misma = sesion()
    assert (await pedir(puerta, misma)).id == (await pedir(puerta, misma)).id
    assert len(opinador.pedidos) == 1


async def test_spec0022_e7_la_respuesta_tardia_se_descarta() -> None:
    opinador = Opinador()
    puerta, almacen = armar(opinador)
    solicitud = await pedir(puerta)
    await puerta.decidir(solicitud.id, False, None, "ana")
    await opinador.responder(("destructiva",))
    assert almacen.filas[solicitud.id].opinion_marcas is None
    assert (await vista(puerta))["opinion"]["estado"] == "sin_opinion"


async def test_spec0022_rf06_base_caida_al_anotar() -> None:
    opinador = Opinador()
    puerta, almacen = armar(opinador)
    await pedir(puerta)
    almacen.caida = True
    await opinador.responder(("dirige",))  # no lanza
    almacen.caida = False
    assert (await vista(puerta))["opinion"]["estado"] == "sin_opinion"


async def test_spec0022_un_reinicio_no_la_deja_consultando() -> None:
    puerta, almacen = armar(Opinador())
    await pedir(puerta)
    nueva = Puerta(almacen)  # otro proceso: sin nada en curso
    assert (await vista(nueva))["opinion"]["estado"] == "sin_opinion"


@pytest.mark.parametrize("marcas", [(), ("datos_sensibles", "destructiva", "dirige"), None])
async def test_spec0022_regla_de_oro_la_decision_no_cambia(
    marcas: tuple[str, ...] | None,
) -> None:
    opinador = Opinador()
    puerta, _ = armar(opinador)
    solicitud = await pedir(puerta)
    await opinador.responder(marcas)
    aprobada = await puerta.decidir(solicitud.id, True, None, "ana")
    assert aprobada.estado == "aprobada"


async def test_spec0022_e8_la_auditoria_dice_que_marcas_habia(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    opinador = Opinador()
    puerta, _ = armar(opinador)
    solicitud = await pedir(puerta)
    await opinador.responder(("dirige",))
    await puerta.decidir(solicitud.id, False, None, "ana")
    eventos = [
        json.loads(r.message) for r in caplog.records if r.name == "agentguard.aprobacion.auditoria"
    ]
    por_resultado = {e["resultado"]: e for e in eventos}
    assert por_resultado["opinion"]["marcas"] == ["dirige"]
    assert por_resultado["negada"]["opinion"] == ["dirige"]
    assert "web" not in caplog.text


async def test_spec0022_e9_el_estado_dice_si_esta_activa() -> None:
    puerta, _ = armar(Opinador())
    assert (await puerta.estado())["opinion"] is True
    sin, _ = armar(None)
    assert (await sin.estado())["opinion"] is False
    await pedir(sin)
    assert "opinion" not in await vista(sin)  # RF-01: como hoy
