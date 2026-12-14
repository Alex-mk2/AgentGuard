"""SPEC-0023 T4 (E4, P-02): la consola muestra lo mismo que antes y el historial no depende de
`LOG_LEVEL`."""

import io
import logging
from collections.abc import Iterator

import pytest

from app.auditoria.oyente import Oyente
from app.core.registro import AUDITADOS, NivelDeConsola, configurar_logging

AUDITOR = "agentguard.secretos.auditoria"
LINEA = '{"agente": "demo", "resultado": "429"}'


@pytest.fixture
def consola() -> Iterator[io.StringIO]:
    """Una salida en la raíz, como la de `basicConfig`."""
    raiz = logging.getLogger()
    nivel_antes = raiz.level
    texto = io.StringIO()
    salida = logging.StreamHandler(texto)
    raiz.addHandler(salida)
    yield texto
    raiz.removeHandler(salida)
    raiz.setLevel(nivel_antes)
    for manejador in raiz.handlers:
        for filtro in [f for f in manejador.filters if isinstance(f, NivelDeConsola)]:
            manejador.removeFilter(filtro)
    for nombre in AUDITADOS:
        logging.getLogger(nombre).setLevel(logging.NOTSET)


@pytest.mark.parametrize("nivel", ["DEBUG", "INFO", "WARNING", "ERROR"])
def test_spec0023_e4_consola_como_antes_e_historial_completo(
    consola: io.StringIO, nivel: str
) -> None:
    configurar_logging(nivel)
    configurar_logging(nivel)  # dos veces no duplica el filtro
    logging.getLogger().setLevel(nivel)  # en las pruebas `basicConfig` no hace nada
    vistos: list[object] = []
    auditor = logging.getLogger(AUDITOR)
    oyente = Oyente(vistos.append)
    auditor.addHandler(oyente)
    try:
        auditor.info(LINEA)
        auditor.warning(LINEA)
    finally:
        auditor.removeHandler(oyente)

    minimo = logging.getLevelNamesMapping()[nivel]
    esperadas = sum(1 for n in (logging.INFO, logging.WARNING) if n >= minimo)
    assert consola.getvalue().count(LINEA) == esperadas
    assert len(vistos) == 2  # el historial los recibe siempre
