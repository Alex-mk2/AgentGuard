"""SPEC-0013, arreglo del razonamiento: la segunda opinión pide al modelo que no «piense».

Con `qwen3.5:4b` en CPU, razonar llevaba una respuesta de 8 s a 253 s, con el mismo resultado: las
marcas llegaban tarde o no llegaban."""

from pathlib import Path

from app.opinion import SegundaOpinion
from app.opinion.config import cargar_configuracion
from tests.opinion_util import ModeloFalso, escribir_config, opinion_de_prueba


async def _las_cuatro_consultas(opinion: SegundaOpinion) -> None:
    """Calentamiento, inspección, Tríada y marcas para quien aprueba."""

    async def recibir(_: tuple[str, ...] | None) -> None:
        return None

    opinion.arrancar()
    await opinion.vaciar()
    await opinion.inyeccion("hola")
    await opinion.patas("herramienta-x", "desc", [])
    opinion.marcas_en_fondo("POST", "prueba.nota", {"texto": "hola"}, recibir)
    await opinion.vaciar()


async def test_spec0013_razonamiento_apagado_en_toda_consulta() -> None:
    modelo = ModeloFalso()
    await _las_cuatro_consultas(opinion_de_prueba(modelo, calentar=True, tope_fondo_s=2))
    assert len(modelo.recibidas) == 4
    assert [cuerpo.get("reasoning_effort") for cuerpo in modelo.recibidas] == ["none"] * 4


async def test_spec0013_razonamiento_encendido_no_manda_el_campo() -> None:
    """Para un servidor que no lo acepte: el pedido queda como antes del arreglo."""
    modelo = ModeloFalso()
    opinion = opinion_de_prueba(modelo, calentar=True, tope_fondo_s=2, razonar=True)
    await _las_cuatro_consultas(opinion)
    assert len(modelo.recibidas) == 4
    assert not any("reasoning_effort" in cuerpo for cuerpo in modelo.recibidas)


def test_spec0013_razonar_apagado_por_defecto(tmp_path: Path) -> None:
    assert cargar_configuracion(escribir_config(tmp_path)).razonar is False
    assert cargar_configuracion(escribir_config(tmp_path, razonar=True)).razonar is True
