"""SPEC-0009 H4: `python -m app.identidad`, con el almacén en memoria."""

import io
from collections.abc import Callable

import pytest

from app.identidad import claves
from app.identidad.__main__ import ErrorCli, ejecutar, leer_clave, main
from tests.dobles.personas import AlmacenPersonasMemoria
from tests.identidad_util import CLAVE, PARAMETROS_PRUEBA, cookie_de, crear_cuenta


def con(clave: str) -> Callable[[], str]:
    return lambda: clave


async def correr(almacen: AlmacenPersonasMemoria, *argumentos: str, clave: str = CLAVE) -> str:
    salida = io.StringIO()
    await ejecutar(list(argumentos), almacen, con(clave), salida, PARAMETROS_PRUEBA)
    return salida.getvalue()


@pytest.fixture
def almacen() -> AlmacenPersonasMemoria:
    return AlmacenPersonasMemoria()


async def test_spec0009_e12_crear(almacen: AlmacenPersonasMemoria) -> None:
    salida = await correr(almacen, "crear", "ana", "--rol", "aprobador", "--nombre", "Ana Pérez")
    assert salida == "ok: crear ana\n"
    cuenta = almacen.cuentas["ana"]
    assert (cuenta.nombre, cuenta.rol, cuenta.activa) == ("Ana Pérez", "aprobador", True)
    assert claves.verificar(CLAVE, cuenta.clave)
    assert CLAVE not in salida and cuenta.clave not in salida


async def test_spec0009_e12_nombre_por_defecto_es_el_usuario(
    almacen: AlmacenPersonasMemoria,
) -> None:
    await correr(almacen, "crear", "luis", "--rol", "lector")
    assert almacen.cuentas["luis"].nombre == "luis"


@pytest.mark.parametrize(
    ("argumentos", "clave"),
    [
        (["crear", "admin", "--rol", "aprobador"], CLAVE),
        (["crear", "Ana", "--rol", "aprobador"], CLAVE),
        (["crear", "ana", "--rol", "aprobador"], "corta"),
        (["crear", "ana", "--rol", "aprobador"], "ana"),
        (["crear", "ana", "--rol", "aprobador", "--nombre", "a\tb"], CLAVE),
    ],
    ids=["reservado", "mayusculas", "clave-corta", "clave-igual-usuario", "nombre-con-control"],
)
async def test_spec0009_e13_e16_rechazos(
    almacen: AlmacenPersonasMemoria, argumentos: list[str], clave: str
) -> None:
    with pytest.raises(ErrorCli) as error:
        await correr(almacen, *argumentos, clave=clave)
    assert clave not in str(error.value) or clave in ("ana", "admin")
    assert almacen.cuentas == {}


async def test_spec0009_e12_no_crea_dos_veces(almacen: AlmacenPersonasMemoria) -> None:
    await correr(almacen, "crear", "ana", "--rol", "aprobador")
    with pytest.raises(ErrorCli, match="ya existe"):
        await correr(almacen, "crear", "ana", "--rol", "lector")
    assert almacen.cuentas["ana"].rol == "aprobador"


@pytest.mark.parametrize(
    ("argumentos", "esperado"),
    [
        (["rol", "ana", "lector"], ("lector", True)),
        (["desactivar", "ana"], ("aprobador", False)),
        (["clave", "ana"], ("aprobador", True)),
    ],
    ids=["rol", "desactivar", "clave"],
)
async def test_spec0009_e15_cambios_cierran_sesiones(
    almacen: AlmacenPersonasMemoria, argumentos: list[str], esperado: tuple[str, bool]
) -> None:
    crear_cuenta(almacen, "ana")
    cookie_de(almacen, "ana")
    anterior = almacen.cuentas["ana"].clave
    salida = await correr(almacen, *argumentos, clave="clave-nueva-de-prueba-456")
    assert salida == f"ok: {argumentos[0]} ana\n"
    cuenta = almacen.cuentas["ana"]
    assert (cuenta.rol, cuenta.activa) == esperado
    assert almacen.sesiones == {}
    if argumentos[0] == "clave":
        assert cuenta.clave != anterior
        assert claves.verificar("clave-nueva-de-prueba-456", cuenta.clave)


async def test_spec0009_e12_activar(almacen: AlmacenPersonasMemoria) -> None:
    crear_cuenta(almacen, "ana", activa=False)
    await correr(almacen, "activar", "ana")
    assert almacen.cuentas["ana"].activa


@pytest.mark.parametrize("orden", ["clave", "desactivar", "activar"])
async def test_spec0009_e12_cuenta_inexistente(almacen: AlmacenPersonasMemoria, orden: str) -> None:
    with pytest.raises(ErrorCli, match="No existe"):
        await correr(almacen, orden, "nadie")


async def test_spec0009_e12_listar_sin_hashes(almacen: AlmacenPersonasMemoria) -> None:
    crear_cuenta(almacen, "luis", "lector", activa=False)
    crear_cuenta(almacen, "ana", "aprobador")
    salida = await correr(almacen, "listar")
    assert salida.splitlines() == [
        "ana\taprobador\tactiva\tAna",
        "luis\tlector\tdesactivada\tLuis",
    ]
    assert "scrypt$" not in salida


def test_spec0009_e13_sin_terminal_lee_una_linea() -> None:
    assert leer_clave(io.StringIO(CLAVE + "\n")) == CLAVE


def test_spec0009_e13_la_clave_no_es_un_argumento() -> None:
    with pytest.raises(SystemExit):
        main(["crear", "ana", "--rol", "aprobador", "--clave", CLAVE])


def test_spec0009_e12_sin_base_configurada(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL_FILE", raising=False)
    assert main(["listar"]) == 1
    assert "DATABASE_URL" in capsys.readouterr().err
