"""SPEC-0022 T2 contra el Postgres local: la migración 006 y `anotar_opinion`. Solo con
`pytest -m integracion`. Vacía la tabla `aprobaciones` (por eso exige localhost)."""

from dataclasses import replace

import pytest

from app.aprobacion import AlmacenPostgres
from app.base import ConexionPostgres
from app.core.errores import ServicioNoDisponible
from tests.test_spec0006_integracion import AHORA, base, solicitud

__all__ = ["base"]  # la fixture que vacía la tabla

pytestmark = pytest.mark.integracion


async def test_spec0022_e7_e8_se_guarda_y_solo_en_una_pendiente(base: ConexionPostgres) -> None:
    almacen = AlmacenPostgres(base)
    pedida = replace(solicitud("a" * 32), opinion_pedida=True)
    nueva, _ = await almacen.crear(pedida, 5, 50, AHORA)
    assert (nueva.opinion_pedida, nueva.opinion_marcas) == (True, None)

    assert await almacen.anotar_opinion(nueva.id, ()) is True
    assert (await almacen.obtener(nueva.id)).opinion_marcas == ()  # type: ignore[union-attr]
    assert await almacen.anotar_opinion(nueva.id, ("destructiva", "dirige")) is True

    decidida = await almacen.decidir(nueva.id, "negada", None, "ana", AHORA, AHORA)
    assert decidida is not None and decidida.opinion_marcas == ("destructiva", "dirige")
    assert await almacen.anotar_opinion(nueva.id, ("datos_sensibles",)) is False


async def test_spec0022_la_base_solo_admite_los_tres_codigos(base: ConexionPostgres) -> None:
    almacen = AlmacenPostgres(base)
    nueva, _ = await almacen.crear(solicitud("b" * 32), 5, 50, AHORA)
    # `app.base` traduce el rechazo del CHECK como cualquier error de la base.
    with pytest.raises(ServicioNoDisponible):
        await almacen.anotar_opinion(nueva.id, ("segura",))
    assert (await almacen.obtener(nueva.id)).opinion_marcas is None  # type: ignore[union-attr]
