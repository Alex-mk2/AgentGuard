"""SPEC-0017 RF-01, RF-02, RF-05: el contrato del almacén de sesiones. Las mismas pruebas corren
contra el doble en memoria y, con `pytest -m integracion`, contra Postgres (vacía la tabla
`sesiones_contencion`, por eso exige localhost)."""

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import SecretStr

from app.base import ConexionPostgres
from app.core.config import Settings
from app.inyeccion.almacen import AlmacenSesionesPostgres, clave
from app.inyeccion.sesiones import AlmacenSesiones, Sesion
from tests.conftest import url_integracion
from tests.dobles.sesiones import AlmacenSesionesMemoria

AHORA = datetime(2026, 12, 11, 17, 0, 0, 123456, tzinfo=UTC)
TTL = timedelta(minutes=30)
LIMITE = AHORA - TTL
ID = "a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6"
OTRO_ID = "z9y8x7w6v5u4t3s2r1q0p9o8n7m6l5k4"


@pytest.fixture(params=["memoria", pytest.param("postgres", marks=pytest.mark.integracion)])
async def almacen(request: pytest.FixtureRequest) -> AsyncIterator[AlmacenSesiones]:
    if request.param == "memoria":
        yield AlmacenSesionesMemoria()
        return
    conexion = ConexionPostgres(Settings(_env_file=None, database_url=SecretStr(url_integracion())))
    await conexion.abrir()
    await conexion.migrar()
    await conexion.execute("TRUNCATE sesiones_contencion")
    try:
        yield AlmacenSesionesPostgres(conexion)
    finally:
        await conexion.cerrar()


def sesion(id_sesion: str = ID, agente: str = "soporte", **cambios: Any) -> Sesion:
    base = Sesion(id_sesion, agente, False, None, None, creada=AHORA)
    return replace(base, **cambios)


def implicita(agente: str = "soporte") -> Sesion:
    return Sesion(f"implicita:{agente}", agente, True, None, None, creada=AHORA)


# --- guardar y leer (RF-01)


async def test_spec0017_rf01_guarda_y_vuelve_igual(almacen: AlmacenSesiones) -> None:
    original = sesion(
        acciones=frozenset({"eco.query", "github.crear_issue"}),
        hosts=("es.wikipedia.org", "api.github.com"),
        version_mcp="2025-06-18",
    )
    await almacen.crear(original, AHORA)
    leida = await almacen.tocar(ID, "soporte", AHORA, LIMITE)
    assert leida is not None
    assert (leida.id, leida.agente, leida.implicita) == (ID, "soporte", False)
    assert leida.acciones == original.acciones and leida.hosts == original.hosts
    assert leida.version_mcp == "2025-06-18" and leida.contaminacion is None
    assert leida.senales == {}


async def test_spec0017_p03_la_huella_vuelve_identica(almacen: AlmacenSesiones) -> None:
    """Con la hora de creación a microsegundos: los boletos pendientes siguen valiendo."""
    original = sesion()
    await almacen.crear(original, AHORA)
    leida = await almacen.tocar(ID, "soporte", AHORA, LIMITE)
    assert leida is not None
    assert leida.huella == original.huella and leida.creada == original.creada


async def test_spec0017_rf01_sin_sesion_o_de_otro_agente_nada(almacen: AlmacenSesiones) -> None:
    await almacen.crear(sesion(), AHORA)
    assert await almacen.tocar(OTRO_ID, "soporte", AHORA, LIMITE) is None
    assert await almacen.tocar(ID, "otro", AHORA, LIMITE) is None
    assert await almacen.tocar(ID, "soporte", AHORA, LIMITE) is not None  # la ajena no la tocó


async def test_spec0017_rf05_vencida_no_se_ve_y_usar_renueva(almacen: AlmacenSesiones) -> None:
    await almacen.crear(sesion(), AHORA)
    mas_tarde = AHORA + timedelta(minutes=29)
    assert await almacen.tocar(ID, "soporte", mas_tarde, mas_tarde - TTL) is not None  # renueva
    mucho_despues = mas_tarde + timedelta(minutes=31)
    assert await almacen.tocar(ID, "soporte", mucho_despues, mucho_despues - TTL) is None


async def test_spec0017_crear_dos_veces_la_implicita_devuelve_la_primera(
    almacen: AlmacenSesiones,
) -> None:
    primera = await almacen.crear(implicita(), AHORA)
    segunda = await almacen.crear(
        replace(implicita(), creada=AHORA + timedelta(seconds=1)), AHORA + timedelta(seconds=1)
    )
    assert segunda.creada == primera.creada and segunda.huella == primera.huella


# --- contaminar y señales (E1 a E4)


async def test_spec0017_e1_contaminar_vale_una_vez_y_se_conserva(almacen: AlmacenSesiones) -> None:
    sesion_ = await almacen.crear(sesion(), AHORA)
    assert await almacen.contaminar(sesion_, "correo", AHORA) is True
    assert await almacen.contaminar(sesion_, "web", AHORA + timedelta(seconds=5)) is False
    leida = await almacen.tocar(ID, "soporte", AHORA, LIMITE)
    assert leida is not None and leida.contaminacion is not None
    assert (leida.contaminacion.origen, leida.contaminacion.desde) == ("correo", AHORA)


async def test_spec0017_e1_la_implicita_cerrada_a_mitad_renace_contaminada(
    almacen: AlmacenSesiones,
) -> None:
    viva = await almacen.crear(implicita(), AHORA)
    assert await almacen.cerrar("implicita:soporte", None, LIMITE) is not None
    assert await almacen.contaminar(viva, "web", AHORA) is True
    leida = await almacen.tocar("implicita:soporte", "soporte", AHORA, LIMITE)
    assert leida is not None and leida.contaminacion is not None
    assert leida.contaminacion.origen == "web"
    assert await almacen.contaminar(viva, "correo", AHORA) is False


async def test_spec0017_la_explicita_cerrada_a_mitad_no_se_vuelve_a_crear(
    almacen: AlmacenSesiones,
) -> None:
    viva = await almacen.crear(sesion(), AHORA)
    await almacen.cerrar(ID, None, LIMITE)
    assert await almacen.contaminar(viva, "web", AHORA) is False
    assert await almacen.tocar(ID, "soporte", AHORA, LIMITE) is None


async def test_spec0017_rf01_las_senales_se_suman(almacen: AlmacenSesiones) -> None:
    sesion_ = await almacen.crear(sesion(), AHORA)
    await almacen.anotar(sesion_, {"iny.instruccion": 2, "iny.rol": 1})
    await almacen.anotar(sesion_, {"iny.instruccion": 3})
    await almacen.anotar(sesion_, {})
    leida = await almacen.tocar(ID, "soporte", AHORA, LIMITE)
    assert leida is not None and dict(leida.senales) == {"iny.instruccion": 5, "iny.rol": 1}


# --- topes, cerrar, vencer y listar


async def test_spec0017_conteo_de_explicitas_vigentes(almacen: AlmacenSesiones) -> None:
    await almacen.crear(sesion(ID), AHORA)
    await almacen.crear(sesion(OTRO_ID, "otro"), AHORA)
    await almacen.crear(implicita(), AHORA)  # la implícita no cuenta para los topes
    viejo = AHORA - timedelta(hours=1)
    await almacen.crear(sesion("v" * 32), viejo)  # vencida
    assert await almacen.contar("soporte", LIMITE) == (1, 2)
    assert await almacen.contar("nadie", LIMITE) == (0, 2)


async def test_spec0017_e5_cerrar_respeta_al_dueno(almacen: AlmacenSesiones) -> None:
    original = await almacen.crear(sesion(), AHORA)
    assert await almacen.cerrar(ID, "otro", LIMITE) is None
    cerrada = await almacen.cerrar(ID, "soporte", LIMITE)
    # La huella permite cancelar las solicitudes de la sesión retirada.
    assert cerrada is not None and cerrada.huella == original.huella
    assert await almacen.cerrar(ID, None, LIMITE) is None


async def test_spec0017_e5_administracion_cierra_cualquiera(almacen: AlmacenSesiones) -> None:
    await almacen.crear(sesion(), AHORA)
    assert await almacen.cerrar(ID, None, LIMITE) is not None


async def test_spec0017_e5_retirar_vencida_solo_si_venció(almacen: AlmacenSesiones) -> None:
    await almacen.crear(sesion(), AHORA)
    assert await almacen.retirar_vencida(ID, LIMITE) is None  # vigente: no se toca
    despues = AHORA + timedelta(hours=1)
    retirada = await almacen.retirar_vencida(ID, despues - TTL)
    assert retirada is not None and retirada.id == ID
    assert await almacen.retirar_vencida(ID, despues - TTL) is None


async def test_spec0017_e5_barrer_devuelve_las_vencidas_con_su_huella(
    almacen: AlmacenSesiones,
) -> None:
    vieja = sesion(ID, creada=AHORA - timedelta(hours=2))
    await almacen.crear(vieja, AHORA - timedelta(hours=1))
    await almacen.crear(sesion(OTRO_ID), AHORA)
    retiradas = await almacen.barrer(LIMITE)
    assert [s.huella for s in retiradas] == [vieja.huella]
    assert retiradas[0].id == vieja.corta  # no hay id: la forma abreviada
    assert [s.corta for s in await almacen.activas(LIMITE)] == [f"{OTRO_ID[:8]}…"]


async def test_spec0017_e9_activas_en_orden_y_con_su_contaminacion(
    almacen: AlmacenSesiones,
) -> None:
    primera = await almacen.crear(implicita(), AHORA)
    await almacen.crear(sesion(creada=AHORA + timedelta(seconds=1)), AHORA)
    await almacen.contaminar(primera, "web", AHORA)
    activas = await almacen.activas(LIMITE)
    assert [s.implicita for s in activas] == [True, False]
    assert activas[0].id == "implicita:soporte" and activas[0].contaminada
    assert not activas[1].contaminada


# --- RF-02: nada de esto es el id


@pytest.mark.integracion
async def test_spec0017_rf02_la_base_no_guarda_el_id_ni_contenido() -> None:
    conexion = ConexionPostgres(Settings(_env_file=None, database_url=SecretStr(url_integracion())))
    await conexion.abrir()
    await conexion.migrar()
    await conexion.execute("TRUNCATE sesiones_contencion")
    try:
        almacen = AlmacenSesionesPostgres(conexion)
        creada = await almacen.crear(sesion(), AHORA)
        await almacen.contaminar(creada, "web", AHORA)
        await almacen.anotar(creada, {"iny.instruccion": 1})
        filas = await conexion.fetch("SELECT t::text AS fila FROM sesiones_contencion t")
        assert len(filas) == 1 and ID not in filas[0]["fila"]
        (columnas,) = await conexion.fetch("SELECT clave FROM sesiones_contencion")
        assert bytes(columnas["clave"]) == clave(ID)
    finally:
        await conexion.cerrar()


async def test_spec0017_ce3_una_lectura_reciente_no_escribe_y_una_vieja_renueva(
    almacen: AlmacenSesiones,
) -> None:
    """Cada escritura espera el fsync de la base: `tocar` renueva solo pasado 1/30 del TTL."""
    await almacen.crear(sesion(), AHORA)
    pronto = AHORA + timedelta(seconds=30)  # menos de un minuto: no renueva
    assert await almacen.tocar(ID, "soporte", pronto, pronto - TTL) is not None
    # Sin renovación, a los 30 min y 30 s de la creación ya venció (con ella seguiría viva).
    casi = AHORA + TTL + timedelta(seconds=30)
    assert await almacen.tocar(ID, "soporte", casi, casi - TTL) is None

    await almacen.crear(sesion(OTRO_ID), AHORA)
    un_rato = AHORA + timedelta(minutes=2)  # más de un minuto: renueva
    assert await almacen.tocar(OTRO_ID, "soporte", un_rato, un_rato - TTL) is not None
    despues = AHORA + TTL + timedelta(seconds=30)
    assert await almacen.tocar(OTRO_ID, "soporte", despues, despues - TTL) is not None
