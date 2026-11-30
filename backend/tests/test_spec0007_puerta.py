"""SPEC-0007 D-01: el boleto por huella, con el almacén en memoria y un reloj falso.

El servidor MCP no tiene boleto: la misma llamada (agente, sesión y huella) consume el aprobado.
"""

import asyncio
from typing import Any

import pytest

from app.aprobacion import Pendiente, Puerta
from app.core.errores import ServicioNoDisponible
from app.inyeccion import Sesion
from tests.dobles.aprobaciones import AlmacenMemoria
from tests.test_spec0006_puerta import (
    CONTAMINADA,
    DATOS,
    PARAMETROS,
    SESION,
    Reloj,
    aprobada,
    sesion,
)


@pytest.fixture
def reloj() -> Reloj:
    return Reloj()


@pytest.fixture
def almacen() -> AlmacenMemoria:
    return AlmacenMemoria()


@pytest.fixture
def puerta(almacen: AlmacenMemoria, reloj: Reloj) -> Puerta:
    return Puerta(almacen, reloj=reloj)


async def por_huella(
    puerta: Puerta,
    actual: Sesion | None = None,
    datos: dict[str, Any] | None = None,
    agente: str = "soporte",
) -> None:
    await puerta.exigir(
        agente,
        actual or SESION,
        "github.crear_issue",
        "POST",
        datos or DATOS,
        PARAMETROS,
        CONTAMINADA,
        None,
        por_huella=True,
    )


async def queda_pendiente(puerta: Puerta, **kwargs: Any) -> str:
    with pytest.raises(Pendiente) as error:
        await por_huella(puerta, **kwargs)
    return error.value.solicitud.id


async def test_spec0007_d01_sin_aprobar_queda_pendiente_y_es_la_misma(puerta: Puerta) -> None:
    primera = await queda_pendiente(puerta)
    assert await queda_pendiente(puerta) == primera  # E16: la idéntica no llena la bandeja


async def test_spec0007_d01_aprobada_se_consume_una_vez(
    puerta: Puerta, almacen: AlmacenMemoria
) -> None:
    id_solicitud = await aprobada(puerta)
    await por_huella(puerta)  # vuelve: se ejecuta
    assert almacen.filas[id_solicitud].estado == "usada"
    nueva = await queda_pendiente(puerta)  # la siguiente pide su propia aprobación
    assert nueva != id_solicitud


async def test_spec0007_d01_llamadas_simultaneas_solo_una(puerta: Puerta) -> None:
    await aprobada(puerta)
    resultados = await asyncio.gather(
        *(por_huella(puerta) for _ in range(10)), return_exceptions=True
    )
    assert sum(1 for r in resultados if r is None) == 1
    # El resto no ejecuta: queda pendiente (una sola solicitud nueva).
    pendientes = {r.solicitud.id for r in resultados if isinstance(r, Pendiente)}
    assert len(pendientes) == 1 and len(resultados) - 1 == sum(
        1 for r in resultados if isinstance(r, Pendiente)
    )


@pytest.mark.parametrize(
    "cambio",
    [
        {"datos": {**DATOS, "valores": {"titulo": "Otro"}}},
        {"actual": sesion("b" * 32)},
        {"agente": "otro", "actual": sesion(agente="otro")},
    ],
    ids=["otro-parametro", "otra-sesion", "otro-agente"],
)
async def test_spec0007_d01_otra_huella_no_consume(puerta: Puerta, cambio: dict[str, Any]) -> None:
    await aprobada(puerta)
    await queda_pendiente(puerta, **cambio)
    await por_huella(puerta)  # el boleto sigue sirviendo para lo aprobado


async def test_spec0007_d01_boleto_vencido_no_se_consume(puerta: Puerta, reloj: Reloj) -> None:
    id_solicitud = await aprobada(puerta)
    reloj.avanzar(5.1)  # SPEC-0006 E11: 5 min para usar el boleto
    assert await queda_pendiente(puerta) != id_solicitud


async def test_spec0007_d01_sesion_cerrada_cancela_el_boleto(puerta: Puerta) -> None:
    await aprobada(puerta)
    puerta.cancelar_sesion(SESION)
    await puerta.esperar_tareas()
    await queda_pendiente(puerta)


async def test_spec0007_d01_sin_por_huella_rest_no_cambia(puerta: Puerta) -> None:
    """SPEC-0006 E8 intacto: por REST, sin cabecera, se pide aprobación aunque haya un boleto."""
    id_solicitud = await aprobada(puerta)
    with pytest.raises(Pendiente) as error:
        await puerta.exigir(
            "soporte",
            SESION,
            "github.crear_issue",
            "POST",
            DATOS,
            PARAMETROS,
            CONTAMINADA,
            None,
        )
    assert error.value.solicitud.id != id_solicitud


async def test_spec0007_d01_base_caida_no_ejecuta(puerta: Puerta, almacen: AlmacenMemoria) -> None:
    await aprobada(puerta)
    almacen.caida = True
    with pytest.raises(ServicioNoDisponible):
        await por_huella(puerta)
