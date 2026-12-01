"""SPEC-0009 RF-01: el almacén de personas contra el Postgres local. Solo con
`pytest -m integracion`. Vacía `personas` y `sesiones_personas` (por eso exige localhost)."""

import io
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr

from app.base import ConexionPostgres
from app.core.config import Settings
from app.core.errores import ServicioNoDisponible
from app.identidad import AlmacenPersonasPostgres, Identidad
from app.identidad.__main__ import ejecutar
from app.identidad.almacen import Cuenta, Vigencia
from tests.conftest import url_integracion
from tests.identidad_util import CLAVE, PARAMETROS_PRUEBA

pytestmark = pytest.mark.integracion

AHORA = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
VIGENCIA = Vigencia()


def conexion_local() -> ConexionPostgres:
    return ConexionPostgres(Settings(_env_file=None, database_url=SecretStr(url_integracion())))


@pytest.fixture
async def base() -> AsyncIterator[ConexionPostgres]:
    conexion = conexion_local()
    await conexion.abrir()
    await conexion.migrar()
    await conexion.execute("TRUNCATE personas CASCADE")
    try:
        yield conexion
    finally:
        await conexion.cerrar()


@pytest.fixture
def almacen(base: ConexionPostgres) -> AlmacenPersonasPostgres:
    return AlmacenPersonasPostgres(base)


def cuenta(usuario: str = "ana", rol: str = "aprobador", activa: bool = True) -> Cuenta:
    return Cuenta(usuario, usuario.capitalize(), rol, "scrypt$10$8$1$AA==$AA==", activa)  # type: ignore[arg-type]


async def test_spec0009_rf01_migracion_idempotente(base: ConexionPostgres) -> None:
    otra = conexion_local()
    await otra.abrir()
    try:
        assert await otra.migrar() == []
    finally:
        await otra.cerrar()
    fila = await base.fetchrow("SELECT nombre FROM migraciones WHERE nombre = '002_identidad.sql'")
    assert fila is not None


@pytest.mark.parametrize(
    "valores",
    [
        ("admin", "Admin", "aprobador"),
        ("Ana", "Ana", "aprobador"),
        ("ana", "Ana", "dueño"),
        ("ana", "", "lector"),
    ],
    ids=["reservado", "mayusculas", "rol-desconocido", "nombre-vacio"],
)
async def test_spec0009_e16_check_de_la_tabla(
    base: ConexionPostgres, valores: tuple[str, str, str]
) -> None:
    """La base rechaza lo que la CLI ya valida: la regla no depende de quién escriba."""
    with pytest.raises(ServicioNoDisponible):  # asyncpg.CheckViolationError, traducido
        await base.execute(
            "INSERT INTO personas (usuario, nombre, rol, clave, creada, cambiada)"
            " VALUES ($1, $2, $3, 'x', now(), now())",
            *valores,
        )


async def test_spec0009_crear_y_leer(almacen: AlmacenPersonasPostgres) -> None:
    assert await almacen.crear(cuenta(), AHORA)
    assert not await almacen.crear(cuenta(rol="lector"), AHORA)  # ya existe
    leida = await almacen.cuenta("ana")
    assert leida is not None and leida.rol == "aprobador"
    assert await almacen.cuenta("nadie") is None


async def test_spec0009_e3_validar_renueva_y_vence(almacen: AlmacenPersonasPostgres) -> None:
    await almacen.crear(cuenta(), AHORA)
    await almacen.abrir_sesion(b"s" * 32, "ana", AHORA, VIGENCIA)
    persona = await almacen.validar_sesion(b"s" * 32, AHORA + timedelta(minutes=29), VIGENCIA)
    assert persona is not None and persona.usuario == "ana"
    # Renovó el uso: 29 minutos después sigue vigente.
    assert await almacen.validar_sesion(b"s" * 32, AHORA + timedelta(minutes=58), VIGENCIA)
    assert await almacen.validar_sesion(b"s" * 32, AHORA + timedelta(minutes=89), VIGENCIA) is None


async def test_spec0009_e3_vence_a_las_12_horas(almacen: AlmacenPersonasPostgres) -> None:
    await almacen.crear(cuenta(), AHORA)
    await almacen.abrir_sesion(b"s" * 32, "ana", AHORA, VIGENCIA)
    momento = AHORA
    for _ in range(35):
        momento += timedelta(minutes=20)
        assert await almacen.validar_sesion(b"s" * 32, momento, VIGENCIA) is not None
    momento += timedelta(minutes=20)
    assert await almacen.validar_sesion(b"s" * 32, momento, VIGENCIA) is None


async def test_spec0009_e15_cambiar_cierra_solo_sus_sesiones(
    almacen: AlmacenPersonasPostgres,
) -> None:
    await almacen.crear(cuenta("ana"), AHORA)
    await almacen.crear(cuenta("luis", "lector"), AHORA)
    await almacen.abrir_sesion(b"a" * 32, "ana", AHORA, VIGENCIA)
    await almacen.abrir_sesion(b"l" * 32, "luis", AHORA, VIGENCIA)
    assert await almacen.cambiar("ana", AHORA, rol="lector")
    assert await almacen.validar_sesion(b"a" * 32, AHORA, VIGENCIA) is None
    assert await almacen.validar_sesion(b"l" * 32, AHORA, VIGENCIA) is not None
    leida = await almacen.cuenta("ana")
    assert leida is not None and leida.rol == "lector" and leida.activa  # lo demás no cambia
    assert not await almacen.cambiar("nadie", AHORA, activa=False)


async def test_spec0009_desactivada_no_valida(almacen: AlmacenPersonasPostgres) -> None:
    await almacen.crear(cuenta(), AHORA)
    await almacen.abrir_sesion(b"s" * 32, "ana", AHORA, VIGENCIA)
    await almacen.base.execute("UPDATE personas SET activa = false")  # sin cerrar sesiones
    assert await almacen.validar_sesion(b"s" * 32, AHORA, VIGENCIA) is None


async def test_spec0009_abrir_poda_las_vencidas(almacen: AlmacenPersonasPostgres) -> None:
    await almacen.crear(cuenta(), AHORA)
    await almacen.abrir_sesion(b"v" * 32, "ana", AHORA, VIGENCIA)
    await almacen.abrir_sesion(b"n" * 32, "ana", AHORA + timedelta(hours=1), VIGENCIA)
    filas = await almacen.base.fetch("SELECT id FROM sesiones_personas")
    assert [bytes(f["id"]) for f in filas] == [b"n" * 32]


async def test_spec0009_cascada_al_borrar_la_cuenta(almacen: AlmacenPersonasPostgres) -> None:
    await almacen.crear(cuenta(), AHORA)
    await almacen.abrir_sesion(b"s" * 32, "ana", AHORA, VIGENCIA)
    await almacen.base.execute("DELETE FROM personas WHERE usuario = 'ana'")
    assert await almacen.base.fetch("SELECT id FROM sesiones_personas") == []


async def test_spec0009_cli_e_ingreso_de_punta_a_punta(almacen: AlmacenPersonasPostgres) -> None:
    salida = io.StringIO()
    await ejecutar(
        ["crear", "ana", "--rol", "aprobador"], almacen, lambda: CLAVE, salida, PARAMETROS_PRUEBA
    )
    identidad = Identidad(almacen, parametros=PARAMETROS_PRUEBA)
    cookie = await identidad.ingresar("ana", CLAVE, "127.0.0.1")
    persona = await identidad.persona(cookie)
    assert persona is not None and persona.rol == "aprobador"
    await ejecutar(["desactivar", "ana"], almacen, lambda: CLAVE, salida, PARAMETROS_PRUEBA)
    assert await identidad.persona(cookie) is None
