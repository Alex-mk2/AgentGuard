"""SPEC-0009 E13, E14, E16: claves con scrypt y reglas de usuario, clave y nombre."""

import pytest

from app.identidad import claves
from tests.identidad_util import CLAVE, PARAMETROS_PRUEBA


def test_spec0009_e14_derivar_y_verificar() -> None:
    guardado = claves.derivar(CLAVE, PARAMETROS_PRUEBA)
    assert guardado.startswith("scrypt$10$8$1$")
    assert CLAVE not in guardado
    assert claves.verificar(CLAVE, guardado)
    assert not claves.verificar(CLAVE + "x", guardado)


def test_spec0009_e14_sal_distinta_en_cada_hash() -> None:
    assert claves.derivar(CLAVE, PARAMETROS_PRUEBA) != claves.derivar(CLAVE, PARAMETROS_PRUEBA)


def test_spec0009_e14_parametros_por_defecto() -> None:
    p = claves.PARAMETROS
    assert (p.log2_n, p.r, p.p) == (15, 8, 1)


@pytest.mark.parametrize(
    "guardado",
    [
        "",
        "texto-cualquiera",
        "bcrypt$10$8$1$AAAA$AAAA",
        "scrypt$x$8$1$AAAA$AAAA",
        "scrypt$10$8$1$no-es-base64!$AAAA",
        "scrypt$30$8$1$AAAAAAAAAAAAAAAAAAAAAA==$AAAA",  # pediría 128 GB: no se calcula
        "scrypt$10$64$1$AAAAAAAAAAAAAAAAAAAAAA==$AAAA",
    ],
    ids=["vacio", "texto", "otro-algoritmo", "n-no-numero", "sal-invalida", "n-enorme", "r-enorme"],
)
def test_spec0009_e14_hash_con_otra_forma_es_falso(guardado: str) -> None:
    assert claves.verificar(CLAVE, guardado) is False


def test_spec0009_e14_clave_demasiado_larga_no_se_calcula() -> None:
    guardado = claves.derivar(CLAVE, PARAMETROS_PRUEBA)
    assert not claves.verificar("x" * (claves.MAXIMO_CLAVE + 1), guardado)


def test_spec0009_e13_reglas_de_clave() -> None:
    assert claves.problema_clave("ana", "corta") is not None
    assert claves.problema_clave("ana.perez.lopez", "Ana.Perez.Lopez") is not None
    assert claves.problema_clave("ana", "x" * (claves.MAXIMO_CLAVE + 1)) is not None
    assert claves.problema_clave("ana", CLAVE) is None
    motivo = claves.problema_clave("ana", "secreta")
    assert motivo is not None and "secreta" not in motivo  # no repite la clave


@pytest.mark.parametrize(
    ("usuario", "valido"),
    [
        ("ana", True),
        ("ana.perez-2", True),
        ("an", False),
        ("Ana", False),
        ("1ana", False),
        ("a" * 33, False),
        ("ana perez", False),
        ("admin", False),  # E16: reservado para las decisiones anteriores
    ],
)
def test_spec0009_e16_reglas_de_usuario(usuario: str, valido: bool) -> None:
    assert (claves.problema_usuario(usuario) is None) is valido


def test_spec0009_e16_reglas_de_nombre() -> None:
    assert claves.problema_nombre("Ana Pérez") is None
    assert claves.problema_nombre("") is not None
    assert claves.problema_nombre("x" * 81) is not None
    assert claves.problema_nombre("Ana\nPérez") is not None
