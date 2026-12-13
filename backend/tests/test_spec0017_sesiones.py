"""SPEC-0017 casos borde de las sesiones sobre el almacén: vencimiento por hora de pared, barrido,
topes contados en el almacén y lo que pasa si cierran la sesión a mitad de una petición."""

import asyncio
from datetime import datetime

import pytest

from app.inyeccion.sesiones import DemasiadasSesiones, Sesion, SesionDesconocida, Sesiones
from tests.dobles.sesiones import AlmacenSesionesMemoria, RelojFalso


class AlmacenContado(AlmacenSesionesMemoria):
    def __init__(self) -> None:
        super().__init__()
        self.barridos = 0

    async def barrer(self, limite: datetime) -> list[Sesion]:
        self.barridos += 1
        return await super().barrer(limite)


@pytest.fixture
def reloj() -> RelojFalso:
    return RelojFalso()


@pytest.fixture
def almacen() -> AlmacenContado:
    return AlmacenContado()


def sesiones(almacen: AlmacenSesionesMemoria, reloj: RelojFalso, **topes: int) -> Sesiones:
    return Sesiones(almacen, 60, reloj, **topes)


# --- E5, RF-05: vencer retira y avisa


async def test_spec0017_e5_las_que_vencieron_con_el_proceso_apagado_se_avisan(
    almacen: AlmacenContado, reloj: RelojFalso
) -> None:
    antes = sesiones(almacen, reloj)
    abierta = await antes.abrir("a", None, None)
    implicita = await antes.resolver("a", None)

    reloj.avanzar(3600)  # el proceso estuvo apagado una hora
    despues = sesiones(almacen, reloj)
    retiradas: list[Sesion] = []
    despues.al_retirar.append(retiradas.append)
    assert await despues.activas() == []

    assert {s.huella for s in retiradas} == {abierta.huella, implicita.huella}
    assert almacen.filas == {}  # E5: también salieron de la base


async def test_spec0017_rf05_el_barrido_corre_como_mucho_una_vez_por_minuto(
    almacen: AlmacenContado, reloj: RelojFalso
) -> None:
    servicio = sesiones(almacen, reloj)
    await servicio.resolver("a", None)
    await servicio.resolver("a", None)
    await servicio.activas()
    assert almacen.barridos == 1
    reloj.avanzar(59)
    await servicio.resolver("a", None)
    assert almacen.barridos == 1
    reloj.avanzar(1)
    await servicio.resolver("a", None)
    assert almacen.barridos == 2


async def test_spec0017_e5_usar_una_vencida_sin_barrer_la_retira_y_avisa(
    almacen: AlmacenContado, reloj: RelojFalso
) -> None:
    servicio = sesiones(almacen, reloj)
    retiradas: list[Sesion] = []
    servicio.al_retirar.append(retiradas.append)
    abierta = await servicio.abrir("a", None, None)
    reloj.avanzar(61)
    servicio._ultimo_barrido = reloj()  # el barrido de este minuto ya pasó: no la vio
    with pytest.raises(SesionDesconocida):
        await servicio.resolver("a", abierta.id)
    assert [s.huella for s in retiradas] == [abierta.huella]
    assert almacen.filas == {}


async def test_spec0017_e5_cerrar_una_vencida_avisa_pero_no_la_da_por_cerrada(
    almacen: AlmacenContado, reloj: RelojFalso
) -> None:
    servicio = sesiones(almacen, reloj)
    retiradas: list[Sesion] = []
    servicio.al_retirar.append(retiradas.append)
    abierta = await servicio.abrir("a", None, None)
    reloj.avanzar(61)
    servicio._ultimo_barrido = reloj()
    assert await servicio.cerrar(abierta.id, "a") is None
    assert [s.huella for s in retiradas] == [abierta.huella]


async def test_spec0017_e5_el_uso_renueva_aunque_pase_un_reinicio(
    almacen: AlmacenContado, reloj: RelojFalso
) -> None:
    abierta = await sesiones(almacen, reloj).abrir("a", None, None)
    reloj.avanzar(50)
    await sesiones(almacen, reloj).resolver("a", abierta.id)  # otro proceso, mismo almacén
    reloj.avanzar(50)
    assert (await sesiones(almacen, reloj).resolver("a", abierta.id)).huella == abierta.huella


# --- RF-05, P-05: los topes se cuentan en el almacén


async def test_spec0017_p05_el_tope_vale_entre_procesos(
    almacen: AlmacenContado, reloj: RelojFalso
) -> None:
    await sesiones(almacen, reloj, max_por_agente=1).abrir("a", None, None)
    with pytest.raises(DemasiadasSesiones):
        await sesiones(almacen, reloj, max_por_agente=1).abrir("a", None, None)
    await sesiones(almacen, reloj, max_por_agente=1).abrir("b", None, None)


async def test_spec0017_p05_peticiones_a_la_vez_no_pasan_el_tope(
    almacen: AlmacenContado, reloj: RelojFalso
) -> None:
    servicio = sesiones(almacen, reloj, max_por_agente=3)
    resultados = await asyncio.gather(
        *(servicio.abrir("a", None, None) for _ in range(8)), return_exceptions=True
    )
    assert sum(isinstance(r, Sesion) for r in resultados) == 3
    assert sum(isinstance(r, DemasiadasSesiones) for r in resultados) == 5


async def test_spec0017_p05_las_implicitas_no_cuentan_para_el_tope(
    almacen: AlmacenContado, reloj: RelojFalso
) -> None:
    servicio = sesiones(almacen, reloj, max_por_agente=1)
    await servicio.resolver("a", None)
    await servicio.abrir("a", None, None)


# --- E4: la marca es una sola y no se pierde


async def test_spec0017_e4_la_primera_contaminacion_vale_entre_procesos(
    almacen: AlmacenContado, reloj: RelojFalso
) -> None:
    uno, otro = sesiones(almacen, reloj), sesiones(almacen, reloj)
    abierta = await uno.abrir("a", None, None)
    en_otro = await otro.resolver("a", abierta.id)
    assert await uno.contaminar(abierta, "web") is True
    assert await otro.contaminar(en_otro, "correo") is False
    final = await uno.resolver("a", abierta.id)
    assert final.contaminacion is not None and final.contaminacion.origen == "web"


async def test_spec0017_e4_dos_contaminaciones_a_la_vez_una_sola_cuenta(
    almacen: AlmacenContado, reloj: RelojFalso
) -> None:
    servicio = sesiones(almacen, reloj)
    abierta = await servicio.abrir("a", None, None)
    a, b = await servicio.resolver("a", abierta.id), await servicio.resolver("a", abierta.id)
    resultados = await asyncio.gather(servicio.contaminar(a, "web"), servicio.contaminar(b, "web"))
    assert sorted(resultados) == [False, True]


async def test_spec0017_p04_la_implicita_cerrada_a_mitad_de_la_peticion_renace_contaminada(
    almacen: AlmacenContado, reloj: RelojFalso
) -> None:
    servicio = sesiones(almacen, reloj)
    en_vuelo = await servicio.resolver("a", None)  # la petición ya la resolvió
    assert await servicio.cerrar("implicita:a", None) is not None  # la cierra quien opera
    assert await servicio.contaminar(en_vuelo, "web") is True  # y llega el contenido no confiable
    # La siguiente petición no recibe una implícita limpia: la marca no se pierde.
    siguiente = await servicio.resolver("a", None)
    assert siguiente.contaminacion is not None and siguiente.contaminacion.origen == "web"


async def test_spec0017_p04_la_explicita_cerrada_a_mitad_de_la_peticion_queda_cerrada(
    almacen: AlmacenContado, reloj: RelojFalso
) -> None:
    servicio = sesiones(almacen, reloj)
    abierta = await servicio.abrir("a", None, None)
    assert await servicio.cerrar(abierta.id, "a") is not None
    assert await servicio.contaminar(abierta, "web") is False
    assert abierta.contaminada  # para lo que le queda a esta petición
    with pytest.raises(SesionDesconocida):
        await servicio.resolver("a", abierta.id)
    assert almacen.filas == {}  # no se reabrió


async def test_spec0017_e4_las_senales_se_suman_en_el_almacen(
    almacen: AlmacenContado, reloj: RelojFalso
) -> None:
    servicio = sesiones(almacen, reloj)
    abierta = await servicio.abrir("a", None, None)
    await servicio.anotar(abierta, {"iny.rol": 1})
    await servicio.anotar(abierta, {"iny.rol": 2, "iny.instruccion": 1})
    releida = await servicio.resolver("a", abierta.id)
    assert dict(releida.senales) == {"iny.rol": 3, "iny.instruccion": 1}
    assert dict(abierta.senales) == {"iny.rol": 3, "iny.instruccion": 1}


# --- Lo que no es una sesión


@pytest.mark.parametrize(
    "id_sesion", ["corto", "x" * 200, "implicita:a", "con espacios 0123456789"]
)
async def test_spec0017_un_id_con_mala_forma_no_llega_al_almacen(
    almacen: AlmacenContado, reloj: RelojFalso, id_sesion: str
) -> None:
    servicio = sesiones(almacen, reloj)
    almacen.fallar_en = {"tocar", "cerrar", "retirar_vencida"}  # si llegara, daría 503
    with pytest.raises(SesionDesconocida):
        await servicio.resolver("a", id_sesion)
    assert await servicio.cerrar(id_sesion, "a") is None
