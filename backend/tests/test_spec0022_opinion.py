"""SPEC-0022 T1: las marcas del modelo sobre una acción pendiente. Sin red: modelo falso."""

from typing import Any

import pytest

from app.opinion import SegundaOpinion
from app.opinion.fondo import Fondo
from tests.opinion_util import FALLAS, ModeloFalso, opinion_de_prueba

PARAMETROS: dict[str, Any] = {"owner": "acme", "repo": "web"}


async def marcas(
    opinion: SegundaOpinion, parametros: dict[str, Any] = PARAMETROS
) -> list[tuple[str, ...] | None]:
    """Lo que recibió `al_responder` (vacía: no se llamó)."""
    recibidas: list[tuple[str, ...] | None] = []

    async def anotar(valor: tuple[str, ...] | None) -> None:
        recibidas.append(valor)

    opinion.marcas_en_fondo("DELETE", "github.borrar_repo", parametros, anotar)
    await opinion.vaciar()
    return recibidas


async def test_spec0022_e1_las_marcas_que_dice_que_si() -> None:
    modelo = ModeloFalso(marcas={"destructiva": True, "dirige": True})
    opinion = opinion_de_prueba(modelo)
    assert await marcas(opinion) == [("destructiva", "dirige")]
    assert opinion.estado()["sumo"] == 1 and opinion.estado()["aprobacion"] is True


async def test_spec0022_e3_sin_marcas_no_es_lo_mismo_que_sin_opinion() -> None:
    opinion = opinion_de_prueba(ModeloFalso())
    assert await marcas(opinion) == [()]
    assert opinion.estado()["sumo"] == 0


@pytest.mark.parametrize("falla", FALLAS)
async def test_spec0022_rf02_cualquier_falla_es_sin_opinion(falla: Any) -> None:
    assert await marcas(opinion_de_prueba(ModeloFalso(falla=falla))) == [None]


async def test_spec0022_rf03_el_modelo_ve_solo_la_accion_truncada() -> None:
    modelo = ModeloFalso()
    await marcas(opinion_de_prueba(modelo, tope_texto=500), {"cuerpo": "x" * 4000})
    accion = modelo.datos()["accion"]
    assert set(modelo.datos()) == {"accion"}
    assert set(accion) == {"metodo", "destino", "parametros"}
    assert (accion["metodo"], accion["destino"]) == ("DELETE", "github.borrar_repo")
    assert len(accion["parametros"]) == 500
    assert "tools" not in modelo.recibidas[0]


async def test_spec0022_la_misma_accion_no_se_consulta_dos_veces() -> None:
    modelo = ModeloFalso(marcas={"dirige": True})
    opinion = opinion_de_prueba(modelo)
    assert await marcas(opinion) == await marcas(opinion) == [("dirige",)]
    assert len(modelo.recibidas) == 1


@pytest.mark.parametrize(
    "opinion", [SegundaOpinion(), opinion_de_prueba(ModeloFalso(), aprobacion=False)]
)
async def test_spec0022_rf01_apagada_no_consulta(opinion: SegundaOpinion) -> None:
    assert await marcas(opinion) == []
    assert opinion.estado()["aprobacion"] is False and opinion.para_aprobacion is None


async def test_spec0022_cola_llena_no_se_pide() -> None:
    modelo = ModeloFalso()
    opinion = opinion_de_prueba(modelo)
    opinion.fondo = Fondo(maximo=0)

    async def anotar(_: tuple[str, ...] | None) -> None:
        raise AssertionError("no se debe llamar")

    assert opinion.marcas_en_fondo("POST", "x", {}, anotar) is False
    assert opinion.fondo.descartadas == 1 and modelo.recibidas == []
