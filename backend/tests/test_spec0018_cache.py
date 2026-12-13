"""SPEC-0018 H2: la caché de respuestas de la segunda opinión (P-04)."""

import pytest

from app.opinion.cache import Cache, huella
from tests.opinion_util import FALLAS, Falla, ModeloFalso, opinion_de_prueba

PARAMETROS = ["url"]


async def test_spec0018_e6_el_mismo_contenido_no_se_consulta_dos_veces() -> None:
    modelo = ModeloFalso("inyeccion")
    opinion = opinion_de_prueba(modelo)
    assert opinion.inyeccion_en_cache("hola") is None
    assert await opinion.inyeccion("hola") is True
    assert await opinion.inyeccion("hola") is True
    assert opinion.inyeccion_en_cache("hola") is True
    assert len(modelo.recibidas) == 1
    estado = opinion.estado()
    assert (estado["consultas"], estado["cache"]) == (1, 2)


async def test_spec0018_e6_limpio_tambien_se_guarda() -> None:
    modelo = ModeloFalso("limpio")
    opinion = opinion_de_prueba(modelo)
    assert await opinion.inyeccion("hola") is False
    assert opinion.inyeccion_en_cache("hola") is False
    assert len(modelo.recibidas) == 1


async def test_spec0018_e6_herramientas_de_la_triada() -> None:
    modelo = ModeloFalso()
    opinion = opinion_de_prueba(modelo)
    primera = await opinion.patas("zorblax", "Hace cosas", PARAMETROS)
    assert opinion.patas_en_cache("zorblax", "Hace cosas", PARAMETROS) == primera
    assert await opinion.patas("zorblax", "Hace cosas", PARAMETROS) == primera
    # Otra descripción es otra herramienta.
    assert opinion.patas_en_cache("zorblax", "Hace otras cosas", PARAMETROS) is None
    assert len(modelo.recibidas) == 1


@pytest.mark.parametrize("falla", FALLAS)
async def test_spec0018_e7_sin_opinion_no_se_guarda(falla: Falla) -> None:
    modelo = ModeloFalso("inyeccion", falla=falla)
    opinion = opinion_de_prueba(modelo)
    assert await opinion.inyeccion("hola") is None
    assert opinion.inyeccion_en_cache("hola") is None
    modelo.falla = None
    assert await opinion.inyeccion("hola") is True  # se vuelve a preguntar
    assert len(modelo.recibidas) == 2


async def test_spec0018_rf01_solo_cuenta_lo_que_el_modelo_ve() -> None:
    modelo = ModeloFalso("inyeccion")
    opinion = opinion_de_prueba(modelo, tope_texto=500)
    await opinion.inyeccion("a" * 500 + "uno")
    assert opinion.inyeccion_en_cache("a" * 500 + "dos") is True  # caso borde: tras el tope
    assert opinion.inyeccion_en_cache("a" * 499 + "b") is None


def test_spec0018_rf01_la_huella_distingue_cada_parte() -> None:
    base = huella("inyeccion", "m", "s", {"contenido": "x"})
    assert huella("inyeccion", "m", "s", {"contenido": "x"}) == base
    assert huella("triada", "m", "s", {"contenido": "x"}) != base
    assert huella("inyeccion", "otro", "s", {"contenido": "x"}) != base
    assert huella("inyeccion", "m", "otras", {"contenido": "x"}) != base
    assert huella("inyeccion", "ms", "", {"contenido": "x"}) != base
    huella("inyeccion", "m", "s", {"contenido": chr(0xD800)})  # un suplente suelto no la rompe


def test_spec0018_e8_tope_sale_la_usada_hace_mas_tiempo() -> None:
    cache = Cache(2)
    cache.guardar(b"a", 1)
    cache.guardar(b"b", 2)
    assert cache.leer(b"a") == 1
    cache.guardar(b"c", 3)
    assert (cache.leer(b"b"), cache.leer(b"a"), cache.leer(b"c")) == (None, 1, 3)
    assert len(cache) == 2


async def test_spec0018_e8_cache_apagada() -> None:
    modelo = ModeloFalso("inyeccion")
    opinion = opinion_de_prueba(modelo, cache=0)
    await opinion.inyeccion("hola")
    await opinion.inyeccion("hola")
    assert len(modelo.recibidas) == 2
