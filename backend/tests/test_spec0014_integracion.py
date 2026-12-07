"""SPEC-0014 contra el Postgres local: la migración 003, la firma en `aprobaciones` y la tabla
`passkeys`. Solo con `pytest -m integracion`. Vacía `aprobaciones` y `personas`: exige
localhost."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr

from app.aprobacion import AlmacenPostgres, Solicitud
from app.base import ConexionPostgres
from app.core.config import Settings
from app.core.errores import ServicioNoDisponible
from app.identidad import AlmacenPasskeysPostgres, AlmacenPersonasPostgres, Passkey
from app.identidad.almacen import Cuenta
from tests.conftest import url_integracion
from tests.firma_util import Autenticador

pytestmark = pytest.mark.integracion

AHORA = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
FIRMA = {
    "credencial": "c" * 43,
    "autenticador": "a" * 60,
    "cliente": "j" * 80,
    "firma": "f" * 90,
    "vence": "2026-12-07T15:05:00Z",
}


def conexion_local() -> ConexionPostgres:
    return ConexionPostgres(Settings(_env_file=None, database_url=SecretStr(url_integracion())))


@pytest.fixture
async def base() -> AsyncIterator[ConexionPostgres]:
    conexion = conexion_local()
    await conexion.abrir()
    await conexion.migrar()
    await conexion.execute("TRUNCATE aprobaciones")
    await conexion.execute("TRUNCATE personas CASCADE")
    try:
        yield conexion
    finally:
        await conexion.cerrar()


def solicitud(id_solicitud: str, requiere_firma: bool = True) -> Solicitud:
    return Solicitud(
        id=id_solicitud,
        agente="soporte",
        sesion=b"s" * 32,
        sesion_corta="abcdefgh…",
        destino="github.borrar_repo",
        metodo="DELETE",
        huella=id_solicitud.encode().ljust(32, b"h"),
        motivo="siempre",
        origen=None,
        estado="pendiente",
        creada=AHORA,
        vence=AHORA + timedelta(minutes=15),
        parametros={"repo": "web"},
        requiere_firma=requiere_firma,
    )


async def _aprobada(almacen: AlmacenPostgres, id_solicitud: str) -> Solicitud:
    creada, _ = await almacen.crear(solicitud(id_solicitud), 10, 100, AHORA)
    decidida = await almacen.decidir(
        creada.id, "aprobada", None, "ana", AHORA, AHORA + timedelta(minutes=5), FIRMA
    )
    assert decidida is not None
    return decidida


# --- la migración


async def test_spec0014_migracion_003_aplicada(base: ConexionPostgres) -> None:
    fila = await base.fetchrow(
        "SELECT count(*) AS n FROM migraciones WHERE nombre = $1", "003_firma_aprobacion.sql"
    )
    assert fila is not None and fila["n"] == 1


# --- la firma en `aprobaciones`


async def test_spec0014_requiere_firma_y_firma_se_guardan(base: ConexionPostgres) -> None:
    almacen = AlmacenPostgres(base)
    decidida = await _aprobada(almacen, "s" * 32)
    assert decidida.requiere_firma is True and decidida.firma == FIRMA
    leida = await almacen.obtener(decidida.id)
    assert leida is not None and leida.firma == FIRMA and leida.requiere_firma


async def test_spec0014_sin_firma_por_defecto(base: ConexionPostgres) -> None:
    almacen = AlmacenPostgres(base)
    creada, _ = await almacen.crear(solicitud("n" * 32, requiere_firma=False), 10, 100, AHORA)
    assert creada.requiere_firma is False and creada.firma is None


async def test_spec0014_negar_no_guarda_firma(base: ConexionPostgres) -> None:
    almacen = AlmacenPostgres(base)
    creada, _ = await almacen.crear(solicitud("g" * 32), 10, 100, AHORA)
    negada = await almacen.decidir(creada.id, "negada", None, "ana", AHORA, AHORA, FIRMA)
    assert negada is not None and negada.firma is None


async def test_spec0014_tomar_firma_una_vez_y_solo_usada(base: ConexionPostgres) -> None:
    almacen = AlmacenPostgres(base)
    decidida = await _aprobada(almacen, "t" * 32)
    # Aprobada y sin usar: todavía no se entrega.
    assert await almacen.tomar_firma(decidida.id) is None
    assert await almacen.consumir(decidida.id, "soporte", decidida.sesion, decidida.huella, AHORA)
    assert await almacen.tomar_firma(decidida.id) == FIRMA
    assert await almacen.tomar_firma(decidida.id) is None
    leida = await almacen.obtener(decidida.id)
    assert leida is not None and leida.firma is None and leida.estado == "usada"


async def test_spec0014_tomar_firma_en_paralelo(base: ConexionPostgres) -> None:
    """De dos lecturas simultáneas, una sola recibe la firma."""
    almacenes = [AlmacenPostgres(base), AlmacenPostgres(base)]
    decidida = await _aprobada(almacenes[0], "p" * 32)
    await almacenes[0].consumir(decidida.id, "soporte", decidida.sesion, decidida.huella, AHORA)
    resultados = await asyncio.gather(*(a.tomar_firma(decidida.id) for a in almacenes))
    assert sorted(r is not None for r in resultados) == [False, True]


async def test_spec0014_vencer_y_cancelar_borran_la_firma(base: ConexionPostgres) -> None:
    almacen = AlmacenPostgres(base)
    vence = await _aprobada(almacen, "v" * 32)
    await almacen.vencer(AHORA + timedelta(minutes=6))
    leida = await almacen.obtener(vence.id)
    assert leida is not None and leida.estado == "vencida" and leida.firma is None

    cancelada = await _aprobada(almacen, "c" * 32)
    await base.execute("UPDATE aprobaciones SET sesion = $1 WHERE id = $2", b"x" * 32, cancelada.id)
    await almacen.cancelar_sesion(b"x" * 32)
    leida = await almacen.obtener(cancelada.id)
    assert leida is not None and leida.estado == "cancelada" and leida.firma is None


# --- `passkeys`


async def _persona(base: ConexionPostgres, usuario: str) -> None:
    await AlmacenPersonasPostgres(base).crear(
        Cuenta(usuario, usuario.capitalize(), "aprobador", "scrypt$x", True), AHORA
    )


def _passkey(autenticador: Autenticador, usuario: str = "ana") -> Passkey:
    return Passkey(autenticador.id, usuario, "Windows Hello", -7, autenticador.spki, AHORA)


async def test_spec0014_passkeys_alta_lista_y_baja(base: ConexionPostgres) -> None:
    await _persona(base, "ana")
    almacen = AlmacenPasskeysPostgres(base)
    autenticador = Autenticador(-7, usuario="ana")
    assert await almacen.crear(_passkey(autenticador), 5)
    assert not await almacen.crear(_passkey(autenticador), 5)  # el mismo id
    leida = await almacen.obtener("ana", autenticador.id)
    assert leida is not None and leida.clave_publica == autenticador.spki
    assert await almacen.obtener("luis", autenticador.id) is None
    assert [p.id for p in await almacen.listar("ana")] == [autenticador.id]
    assert not await almacen.borrar("luis", autenticador.id)
    assert await almacen.borrar("ana", autenticador.id)
    assert await almacen.listar("ana") == []


async def test_spec0014_passkeys_tope(base: ConexionPostgres) -> None:
    await _persona(base, "ana")
    almacen = AlmacenPasskeysPostgres(base)
    for _ in range(2):
        assert await almacen.crear(_passkey(Autenticador(-8, usuario="ana")), 2)
    assert not await almacen.crear(_passkey(Autenticador(-8, usuario="ana")), 2)


async def test_spec0014_passkeys_se_borran_con_la_persona(base: ConexionPostgres) -> None:
    await _persona(base, "ana")
    almacen = AlmacenPasskeysPostgres(base)
    await almacen.crear(_passkey(Autenticador(-7, usuario="ana")), 5)
    await base.execute("DELETE FROM personas WHERE usuario = 'ana'")
    assert await almacen.listar("ana") == []


async def test_spec0014_passkeys_check_de_la_tabla(base: ConexionPostgres) -> None:
    await _persona(base, "ana")
    almacen = AlmacenPasskeysPostgres(base)
    autenticador = Autenticador(-7, usuario="ana")
    malas = [
        replace(_passkey(autenticador), algoritmo=-1),
        replace(_passkey(autenticador), id="corto"),
        replace(_passkey(autenticador), clave_publica=b"x" * 2000),
        replace(_passkey(autenticador), nombre=""),
        replace(_passkey(autenticador), usuario="nadie"),  # sin persona
    ]
    for mala in malas:
        # La base rechaza lo que la ruta ya valida (asyncpg, traducido como en SPEC-0009).
        with pytest.raises(ServicioNoDisponible):
            await almacen.crear(mala, 5)
