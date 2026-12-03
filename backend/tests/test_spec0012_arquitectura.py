"""SPEC-0012 RF-01: el agente de referencia es un cliente aparte.

`agente_referencia` no importa nada de AgentGuard (`app`) ni de sus pruebas, y AgentGuard no lo
importa a él. Si el agente necesitara algo de adentro, la demostración dejaría de valer: un agente
real solo tiene el protocolo MCP."""

import ast
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
AGENTE = RAIZ / "agente" / "agente_referencia"
APP = RAIZ / "backend" / "app"


def _raices_importadas(archivo: Path) -> set[str]:
    raices: set[str] = set()
    for nodo in ast.walk(ast.parse(archivo.read_text(encoding="utf-8"))):
        if isinstance(nodo, ast.Import):
            raices |= {alias.name.split(".")[0] for alias in nodo.names}
        elif isinstance(nodo, ast.ImportFrom) and nodo.module and nodo.level == 0:
            raices.add(nodo.module.split(".")[0])
    return raices


def test_spec0012_rf01_el_agente_no_importa_agentguard() -> None:
    archivos = list(AGENTE.rglob("*.py"))
    assert archivos, "no se encontró el paquete del agente"
    infractores = [
        f"{archivo.relative_to(RAIZ)} → {raiz}"
        for archivo in archivos
        for raiz in _raices_importadas(archivo)
        if raiz in {"app", "tests", "backend"}
    ]
    assert infractores == []


def test_spec0012_rf01_agentguard_no_importa_el_agente() -> None:
    infractores = [
        str(archivo.relative_to(RAIZ))
        for archivo in APP.rglob("*.py")
        if "agente_referencia" in _raices_importadas(archivo)
    ]
    assert infractores == []
