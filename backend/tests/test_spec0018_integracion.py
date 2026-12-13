"""SPEC-0018 P-05 contra el Postgres local: la señal que llega tarde se anota en la sesión que leyó
el contenido, nunca en otra que reusa su id. Solo con `pytest -m integracion`. Vacía
`sesiones_contencion` (por eso exige localhost)."""

from collections.abc import AsyncIterator

import pytest

from app.agentes import Agente
from app.base import ConexionPostgres
from app.inyeccion import AlmacenSesionesPostgres, Contencion
from tests.opinion_util import ModeloFalso, opinion_de_prueba
from tests.test_spec0006_integracion import conexion_local

pytestmark = pytest.mark.integracion


@pytest.fixture
async def base() -> AsyncIterator[ConexionPostgres]:
    conexion = conexion_local()
    await conexion.abrir()
    await conexion.migrar()
    await conexion.execute("TRUNCATE sesiones_contencion")
    try:
        yield conexion
    finally:
        await conexion.cerrar()


async def test_spec0018_la_senal_tardia_solo_va_a_su_sesion(base: ConexionPostgres) -> None:
    opinion = opinion_de_prueba(ModeloFalso("inyeccion", demora=0.3), tope_fondo_s=5)
    contencion = Contencion(opinion=opinion, almacen=AlmacenSesionesPostgres(base))
    agente = Agente(id="a", acciones=[])

    sesion = await contencion.sesion(agente, None)
    await contencion.ingerir(sesion, agente, "web", "hola")
    await opinion.vaciar()
    assert (await contencion.sesion(agente, None)).senales == {"iny.modelo": 1}

    # Cerrar la implícita antes de la respuesta: la nueva reusa el id y queda limpia.
    await contencion.ingerir(sesion, agente, "web", "otra lectura")
    assert await contencion.cerrar(sesion.id, None, "alex")
    nueva = await contencion.sesion(agente, None)
    assert nueva.id == sesion.id
    await opinion.vaciar()
    actual = await contencion.sesion(agente, None)
    assert not actual.senales and not actual.contaminada
    assert contencion.contadores["iny.modelo"] == 2
    await opinion.cerrar()
