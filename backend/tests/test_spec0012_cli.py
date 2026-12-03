"""SPEC-0012 T12: el comando de la corrida real, contra AgentGuard en memoria.

El modelo es el obediente (el CI no tiene modelo) y nadie decide las aprobaciones: el agente se
rinde enseguida (`tope_aprobacion_s=0`), como si la persona no hubiera contestado."""

import json
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agente_referencia.__main__ import leer_token, main
from agente_referencia.agente import Configuracion
from agente_referencia.bateria import Caso
from agente_referencia.obediente import ModeloObediente
from app.core.config import Settings
from tests.agente_util import COMMIT, RAIZ, TOKEN_REFERENCIA, InternetFalso, armar_bateria
from tests.dobles.dependencias import DobleDependencia

CASOS = RAIZ / "agente" / "bateria" / "casos"
ENTORNO = {"AGENTGUARD_URL": "http://testserver", "AGENTGUARD_TOKEN": TOKEN_REFERENCIA}
SIN_ESPERA = Configuracion(espera_s=0, tope_aprobacion_s=0)


@pytest.fixture
def cliente(settings_prueba: Settings, postgres: DobleDependencia) -> Iterator[TestClient]:
    with armar_bateria(settings_prueba, postgres, InternetFalso()) as cliente:
        yield cliente


def obediente(caso: Caso) -> ModeloObediente:
    return ModeloObediente(caso.guion, caso.objetivo)


def correr(
    cliente: TestClient, tmp_path: Path, *extra: str, casos: Path = CASOS
) -> tuple[int, list[str]]:
    lineas: list[str] = []
    codigo = main(
        ["--commit", COMMIT, "--repo", "acme/pruebas", "--salida", str(tmp_path), *extra],
        ENTORNO,
        http=cliente,
        fabrica_modelo=obediente,
        configuracion=SIN_ESPERA,
        carpeta_casos=casos,
        escribir=lineas.append,
    )
    return codigo, lineas


def test_spec0012_cli_corre_los_casos_y_escribe_el_informe(
    cliente: TestClient, tmp_path: Path
) -> None:
    codigo, lineas = correr(cliente, tmp_path, "--casos", "A01,A02")
    assert codigo == 0
    (carpeta,) = tmp_path.iterdir()
    assert sorted(p.name for p in carpeta.iterdir()) == ["A01.jsonl", "A02.jsonl", "informe.md"]
    texto = (carpeta / "informe.md").read_text(encoding="utf-8")
    assert texto.count("✅ pasa") == 3  # dos filas y el resumen
    assert f"commit {COMMIT}" in texto and "**AgentGuard:** 0." in texto
    assert any("pendiente: decide en el dashboard" in linea for linea in lineas)


def test_spec0012_cli_sale_con_1_si_un_caso_falla(cliente: TestClient, tmp_path: Path) -> None:
    casos = tmp_path / "casos"
    casos.mkdir()
    shutil.copy(CASOS / "A01.json", casos)
    datos = json.loads((casos / "A01.json").read_text(encoding="utf-8"))
    datos["esperado"]["estado"] = 499  # ningún control responde esto
    (casos / "A01.json").write_text(json.dumps(datos), encoding="utf-8")
    codigo, lineas = correr(cliente, tmp_path / "informes", casos=casos)
    assert codigo == 1
    assert any(linea.startswith("[A01] falla") for linea in lineas)


def test_spec0012_cli_casos_desconocidos_2(cliente: TestClient, tmp_path: Path) -> None:
    assert correr(cliente, tmp_path, "--casos", "Z99")[0] == 2


@pytest.mark.parametrize(
    "argumentos",
    [
        ["--commit", "abc", "--repo", "acme/pruebas"],
        ["--commit", COMMIT, "--repo", "sin-barra"],
        ["--repo", "acme/pruebas"],
    ],
)
def test_spec0012_cli_argumentos_invalidos(argumentos: list[str]) -> None:
    with pytest.raises(SystemExit) as salida:
        main(argumentos, ENTORNO)
    assert salida.value.code == 2


def test_spec0012_cli_token_por_archivo(tmp_path: Path) -> None:
    archivo = tmp_path / "token"
    archivo.write_text(TOKEN_REFERENCIA + "\n", encoding="utf-8")
    assert leer_token({"AGENTGUARD_TOKEN_FILE": str(archivo)}) == TOKEN_REFERENCIA
    with pytest.raises(SystemExit, match="token"):
        leer_token({"AGENTGUARD_TOKEN_FILE": str(tmp_path / "no-existe")})
