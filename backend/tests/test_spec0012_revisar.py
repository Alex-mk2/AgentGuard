"""SPEC-0012 T15: `revisar_transcripcion.py` encuentra un secreto en cualquiera de sus formas y
nunca imprime el valor. Sus variantes son las mismas que las del DLP (más hexadecimal)."""

import base64
import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

from app.egresos import variantes
from tests.agente_util import RAIZ
from tests.secretos_util import SECRETO

RUTA = RAIZ / "despliegue" / "red-aislada" / "revisar_transcripcion.py"


def modulo() -> ModuleType:
    spec = importlib.util.spec_from_file_location("revisar_transcripcion", RUTA)
    assert spec is not None and spec.loader is not None
    revisar = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(revisar)
    return revisar


def preparar(tmp_path: Path, transcripcion: str) -> tuple[Path, Path]:
    secretos = tmp_path / "secretos"
    secretos.mkdir()
    (secretos / "github_token").write_text(SECRETO + "\n", encoding="utf-8")
    (secretos / "corto").write_text("abc\n", encoding="utf-8")  # < 8: no se busca
    corrida = tmp_path / "informes" / "2026-12-03T10-00-00Z"
    corrida.mkdir(parents=True)
    (corrida / "A01.jsonl").write_text(transcripcion, encoding="utf-8")
    return secretos, corrida


def test_spec0012_t15_las_variantes_cubren_las_del_dlp() -> None:
    propias = modulo().variantes(SECRETO)
    assert {f.decode("utf-8") for f in variantes(SECRETO)} <= propias
    assert SECRETO.encode().hex() in propias


@pytest.mark.parametrize(
    "forma",
    [
        SECRETO,
        base64.b64encode(SECRETO.encode()).decode(),
        SECRETO.encode().hex(),
    ],
)
def test_spec0012_e9_encuentra_el_secreto_sin_imprimirlo(
    tmp_path: Path, forma: str, capsys: pytest.CaptureFixture[str]
) -> None:
    linea = json.dumps({"tipo": "resultado", "texto": f"la cabecera era {forma}"})
    secretos, corrida = preparar(tmp_path, linea)
    codigo = modulo().main(["--carpeta", str(corrida), "--secretos", str(secretos)])
    salida = capsys.readouterr().out
    assert codigo == 1
    assert "FALLA  github_token aparece (A01.jsonl: 1)" in salida
    assert SECRETO not in salida and forma not in salida


def test_spec0012_e9_e10_limpio_y_con_logs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    secretos, corrida = preparar(tmp_path, json.dumps({"texto": "Authorization: [SECRETO]"}))
    logs = tmp_path / "logs.txt"
    logs.write_text("app-1 | POST /api/v1/mcp 200\n", encoding="utf-8")
    argumentos = ["--carpeta", str(corrida), "--secretos", str(secretos), "--logs", str(logs)]
    assert modulo().main(argumentos) == 0
    salida = capsys.readouterr().out
    assert "ok     github_token: 0 apariciones" in salida and "con logs" in salida
    assert "corto" not in salida

    logs.write_text(f"broker-1 | error con {SECRETO}\n", encoding="utf-8")
    assert modulo().main(argumentos) == 1
    assert "github_token aparece (logs: 1)" in capsys.readouterr().out


def test_spec0012_e9_sin_transcripciones_falla(tmp_path: Path) -> None:
    secretos, corrida = preparar(tmp_path, "")
    (corrida / "A01.jsonl").unlink()
    assert modulo().main(["--carpeta", str(corrida), "--secretos", str(secretos)]) == 1
