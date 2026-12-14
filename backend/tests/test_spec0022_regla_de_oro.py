"""SPEC-0022, criterio de éxito: la regla de oro en la aprobación.

Con un modelo que no marca nada, que marca todo, que está caído o que responde basura, las pruebas
de aprobación de SPEC-0006, 0014, 0015 y 0021 pasan sin cambios: se corren otra vez en un proceso
aparte con `AGENTGUARD_PRUEBA_OPINION` (ver `tests/broker_util.py`).
"""

import os
import subprocess  # nosec B404 — corre pytest sobre este mismo repo, sin entrada externa
import sys
from pathlib import Path

import pytest

from app.core.config import Settings
from tests.broker_util import VARIABLE_OPINION, crear_app
from tests.dobles.dependencias import DobleDependencia

BACKEND = Path(__file__).resolve().parents[1]
PRUEBAS = [
    "tests/test_spec0006_api.py",
    "tests/test_spec0014_flujo.py",
    "tests/test_spec0015_flujo.py",
    "tests/test_spec0021_aviso.py",
]


def test_spec0022_el_entorno_si_conecta_la_opinion_a_la_puerta(
    monkeypatch: pytest.MonkeyPatch, settings_prueba: Settings, postgres: DobleDependencia
) -> None:
    """Sin esto, la prueba de abajo podría pasar porque el modelo nunca entró."""
    monkeypatch.setenv(VARIABLE_OPINION, "marca_todo")
    app = crear_app(settings_prueba, [postgres])
    assert app.state.puerta.opinador == app.state.opinion.marcas_en_fondo
    assert all(app.state.opinion.canal.marcas.values())


@pytest.mark.parametrize("modelo", ["limpio", "marca_todo", "caido", "no_json"])
def test_spec0022_regla_de_oro_la_aprobacion_decide_igual(modelo: str) -> None:
    entorno = {**os.environ, VARIABLE_OPINION: modelo}
    resultado = subprocess.run(  # nosec B603 — argumentos fijos, sin shell
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *PRUEBAS],
        cwd=BACKEND,
        env=entorno,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert resultado.returncode == 0, resultado.stdout[-3000:]
    assert " passed" in resultado.stdout and "failed" not in resultado.stdout
