"""SPEC-0017 P-03: la huella de aprobación vive en la sesión y no cambia de valor."""

import hashlib
from datetime import UTC, datetime

from app.aprobacion.huella import huella_sesion
from app.inyeccion.sesiones import Sesion


def test_spec0017_p03_la_huella_es_la_de_siempre() -> None:
    """Los boletos y solicitudes que ya existen siguen valiendo: misma fórmula que SPEC-0006."""
    creada = datetime(2026, 12, 11, 17, 0, 0, 123456, tzinfo=UTC)
    sesion = Sesion("implicita:soporte", "soporte", True, None, None, 0.0, creada=creada)
    esperada = hashlib.sha256(f"implicita:soporte\n{creada.isoformat()}".encode()).digest()
    assert sesion.huella == esperada == huella_sesion(sesion)


def test_spec0017_p03_una_sesion_cargada_conserva_su_huella() -> None:
    """Una sesión que vuelve de la base trae su huella: no se recalcula con un id que ya no hay."""
    guardada = hashlib.sha256(b"otra-cosa").digest()
    sesion = Sesion("abcd1234…", "soporte", False, None, None, 0.0, huella=guardada)
    assert huella_sesion(sesion) == guardada


def test_spec0017_p03_la_implicita_que_renace_tiene_otra_huella() -> None:
    primera = Sesion("implicita:soporte", "soporte", True, None, None, 0.0)
    segunda = Sesion(
        "implicita:soporte",
        "soporte",
        True,
        None,
        None,
        0.0,
        creada=datetime(2030, 1, 1, tzinfo=UTC),
    )
    assert primera.huella != segunda.huella
