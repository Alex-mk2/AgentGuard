"""SPEC-0018 H1 y H3: el segundo plano y el calentamiento (P-02, P-03, P-07)."""

import asyncio
import logging
from collections.abc import Callable

import pytest

from app.opinion import SegundaOpinion
from app.opinion.fondo import Fondo, Trabajo
from tests.opinion_util import ModeloFalso, opinion_de_prueba


class Avisos:
    def __init__(self) -> None:
        self.veces = 0

    async def __call__(self) -> None:
        self.veces += 1


async def hasta(condicion: Callable[[], bool], tope: float = 2) -> None:
    async with asyncio.timeout(tope):
        while not condicion():  # noqa: ASYNC110 (sondeo acotado por el tope)
            await asyncio.sleep(0.005)


async def test_spec0018_e1_en_fondo_no_espera_y_avisa_despues() -> None:
    modelo = ModeloFalso("inyeccion", demora=0.05)
    opinion = opinion_de_prueba(modelo, tope_fondo_s=2)
    avisos = Avisos()
    opinion.en_fondo("hola", avisos)
    assert avisos.veces == 0 and opinion.estado()["fondo"]["pendientes"] == 1
    await opinion.vaciar()
    assert avisos.veces == 1 and opinion.estado()["fondo"]["pendientes"] == 0
    assert opinion.inyeccion_en_cache("hola") is True


async def test_spec0018_e2_limpio_no_avisa() -> None:
    opinion = opinion_de_prueba(ModeloFalso("limpio"))
    avisos = Avisos()
    opinion.en_fondo("hola", avisos)
    await opinion.vaciar()
    assert avisos.veces == 0


async def test_spec0018_e4_lo_que_decide_pasa_delante_y_lo_de_fondo_se_reintenta() -> None:
    modelo = ModeloFalso("inyeccion", demora=5)
    opinion = opinion_de_prueba(modelo, tope_s=2, tope_fondo_s=10, concurrencia=1)
    avisos = Avisos()
    opinion.en_fondo("de fondo", avisos)
    await hasta(lambda: len(modelo.recibidas) == 1)
    modelo.demora = 0
    # Con `concurrencia: 1` y el de fondo colgado, la que decide responde igual.
    async with asyncio.timeout(1):
        assert await opinion.inyeccion("decide") is True
    await opinion.vaciar()
    assert modelo.canceladas == 1 and avisos.veces == 1
    assert [modelo.datos(i)["contenido"] for i in range(3)] == ["de fondo", "decide", "de fondo"]
    estado = opinion.estado()
    assert (estado["consultas"], estado["respondidas"]) == (2, 2)  # la cortada no cuenta


async def test_spec0018_e4_mientras_decide_no_arranca_nada_de_fondo() -> None:
    modelo = ModeloFalso("limpio", demora=0.1)
    opinion = opinion_de_prueba(modelo, tope_s=2, tope_fondo_s=2)
    decisiva = asyncio.create_task(opinion.inyeccion("decide"))
    await hasta(lambda: len(modelo.recibidas) == 1)
    opinion.en_fondo("de fondo", Avisos())
    await asyncio.sleep(0.03)
    assert len(modelo.recibidas) == 1
    await decisiva
    await opinion.vaciar()
    assert len(modelo.recibidas) == 2 and modelo.canceladas == 0


async def test_spec0018_e5_cola_llena_se_descarta_y_se_cuenta(
    caplog: pytest.LogCaptureFixture,
) -> None:
    opinion = opinion_de_prueba(ModeloFalso("limpio", demora=0.05), tope_fondo_s=2)
    opinion.fondo = Fondo(maximo=1)
    opinion.en_fondo("uno", Avisos())
    with caplog.at_level(logging.WARNING):
        opinion.en_fondo("dos secreto", Avisos())
    assert opinion.estado()["fondo"] == {"pendientes": 1, "descartadas": 1}
    assert "secreto" not in caplog.text
    await opinion.vaciar()


async def test_spec0018_p03_repetidos_en_la_cola_cuestan_una_consulta() -> None:
    modelo = ModeloFalso("inyeccion")
    opinion = opinion_de_prueba(modelo)
    avisos = Avisos()
    for _ in range(3):
        opinion.en_fondo("hola", avisos)
    await opinion.vaciar()
    assert avisos.veces == 3 and len(modelo.recibidas) == 1


async def test_spec0018_borde_un_trabajo_que_falla_no_detiene_la_cola(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def romper(_: object) -> None:
        raise RuntimeError("contenido privado")

    async def nada() -> object:
        return None

    fondo, avisos = Fondo(), Avisos()

    async def avisar(_: object) -> None:
        await avisos()

    fondo.encolar(Trabajo(nada, romper))
    fondo.encolar(Trabajo(nada, avisar))
    with caplog.at_level(logging.WARNING):
        await fondo.vaciar()
    assert avisos.veces == 1
    assert "RuntimeError" in caplog.text and "privado" not in caplog.text


async def test_spec0018_rf04_cerrar_cancela_sin_esperar() -> None:
    modelo = ModeloFalso("inyeccion", demora=30)
    opinion = opinion_de_prueba(modelo, tope_fondo_s=60)
    avisos = Avisos()
    opinion.en_fondo("uno", avisos)
    opinion.en_fondo("dos", avisos)
    await hasta(lambda: len(modelo.recibidas) == 1)
    async with asyncio.timeout(1):
        await opinion.cerrar()
    assert modelo.cerrado and modelo.canceladas == 1 and avisos.veces == 0
    opinion.en_fondo("tres", avisos)  # cerrada: se descarta sin romper
    assert opinion.estado()["fondo"]["pendientes"] == 0


async def test_spec0018_e10_calienta_sin_demorar_ni_contar() -> None:
    modelo = ModeloFalso("inyeccion", demora=0.05)
    opinion = opinion_de_prueba(modelo, calentar=True, tope_fondo_s=2)
    opinion.arrancar()
    assert modelo.recibidas == []  # aún no corrió: no demora
    await opinion.vaciar()
    assert len(modelo.recibidas) == 1
    estado = opinion.estado()
    assert (estado["consultas"], estado["respondidas"], estado["sumo"]) == (0, 0, 0)


async def test_spec0018_e10_si_falla_solo_queda_en_el_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    opinion = opinion_de_prueba(ModeloFalso(falla="caido"), calentar=True)
    with caplog.at_level(logging.WARNING):
        opinion.arrancar()
        await opinion.vaciar()
    assert "al calentarlo" in caplog.text
    assert opinion.estado()["sin_opinion"]["caido"] == 0


async def test_spec0018_rf05_apagada_no_hace_nada() -> None:
    opinion = SegundaOpinion()
    opinion.arrancar()
    opinion.en_fondo("hola", Avisos())
    assert opinion.inyeccion_en_cache("hola") is None
    await opinion.vaciar()
    assert opinion.estado()["fondo"] == {"pendientes": 0, "descartadas": 0}
    await opinion.cerrar()
