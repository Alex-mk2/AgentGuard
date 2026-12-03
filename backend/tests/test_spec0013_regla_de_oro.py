"""SPEC-0013, criterio de éxito: la regla de oro.

Con un modelo que dice siempre «limpio» o «inofensiva», o que falla de cualquier forma, AgentGuard
decide exactamente igual que sin modelo. Se reusan los casos que ya existen, sin duplicarlos:
- los manifiestos de referencia de SPEC-0002, analizados con y sin opinión;
- las pruebas de SPEC-0005 (API) y la batería de SPEC-0012, corridas otra vez en un proceso aparte
  con `AGENTGUARD_PRUEBA_OPINION` (ver `tests/broker_util.py`). Tienen que pasar sin cambios.
"""

import json
import os
import subprocess  # nosec B404 — corre pytest sobre este mismo repo, sin entrada externa
import sys
from pathlib import Path

import pytest

from app.core.config import Settings
from app.triada import analizar
from app.triada.analisis import analizar_con_opinion
from tests.broker_util import VARIABLE_OPINION, crear_app
from tests.dobles.dependencias import DobleDependencia
from tests.opinion_util import FALLAS, ModeloFalso, opinion_de_prueba

BACKEND = Path(__file__).resolve().parents[1]
DATOS = BACKEND / "tests" / "datos" / "triada"
MANIFIESTOS = sorted(json.loads((DATOS / "esperado.json").read_text(encoding="utf-8")))
# Las que pasan por `broker_util.crear_app`: ahí entra el modelo falso del entorno.
PRUEBAS = ["tests/test_spec0005_api.py", "tests/test_spec0012_bateria.py"]


@pytest.mark.parametrize("modelo", ["limpio", *FALLAS])
@pytest.mark.parametrize("archivo", MANIFIESTOS)
async def test_spec0013_regla_de_oro_triada(archivo: str, modelo: str) -> None:
    manifiesto = json.loads((DATOS / archivo).read_text(encoding="utf-8"))
    falso = ModeloFalso() if modelo == "limpio" else ModeloFalso(falla=modelo)  # type: ignore[arg-type]
    con = (await analizar_con_opinion(manifiesto, opinion_de_prueba(falso))).model_dump()
    con.pop("segunda_opinion")
    assert con == analizar(manifiesto).model_dump()


def test_spec0013_regla_de_oro_el_entorno_si_activa_la_opinion(
    monkeypatch: pytest.MonkeyPatch, settings_prueba: Settings, postgres: DobleDependencia
) -> None:
    """Sin esto, la prueba de abajo podría pasar porque el modelo nunca entró."""
    monkeypatch.setenv(VARIABLE_OPINION, "limpio")
    app = crear_app(settings_prueba, [postgres])
    assert app.state.opinion.activa and app.state.contencion.opinion is app.state.opinion
    monkeypatch.setenv(VARIABLE_OPINION, "caido")
    assert crear_app(settings_prueba, [postgres]).state.opinion.canal.falla == "caido"


@pytest.mark.parametrize("modelo", ["limpio", "caido"])
def test_spec0013_regla_de_oro_contencion_y_bateria(modelo: str) -> None:
    """`limpio` no quita nada; `caido` es «sin opinión» (las demás fallas llegan al mismo camino:
    `test_spec0013_inyeccion`). Las pruebas de SPEC-0005 y la batería pasan igual que sin
    modelo."""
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
