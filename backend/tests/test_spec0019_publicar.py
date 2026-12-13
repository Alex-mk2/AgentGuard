"""SPEC-0019: publicar la imagen en GHCR.

Dos cosas: las garantías del workflow (quién puede escribir, cuándo, qué se publica) y la lógica de
`publicar.sh`, que corre de verdad contra dobles de `curl`, `docker` y `gh`.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

RAIZ = Path(__file__).resolve().parents[2]
FLUJOS = RAIZ / ".github" / "workflows"
GUION = RAIZ / "despliegue" / "publicar" / "publicar.sh"

COMMIT = "a" * 40
OTRO_COMMIT = "b" * 40
DIGEST_VIEJO = "sha256:" + "1" * 64
DIGEST_NUEVO = "sha256:" + "2" * 64


def _flujo(nombre: str) -> dict[Any, Any]:
    datos = yaml.safe_load((FLUJOS / nombre).read_text(encoding="utf-8"))
    assert isinstance(datos, dict)
    return datos


def _pasos(trabajo: dict[str, Any]) -> str:
    return "\n".join(str(p.get("run", "")) + str(p.get("uses", "")) for p in trabajo["steps"])


# --- El workflow ---


def test_spec0019_rf01_solo_publicar_puede_escribir() -> None:
    flujo = _flujo("publicar.yml")
    assert flujo["permissions"] == {"contents": "read"}
    assert "permissions" not in flujo["jobs"]["comprobar"]
    assert flujo["jobs"]["publicar"]["permissions"] == {
        "contents": "read",
        "packages": "write",
        "id-token": "write",
        "attestations": "write",
    }


def test_spec0019_e4_un_pr_no_publica() -> None:
    publicar = _flujo("publicar.yml")["jobs"]["publicar"]
    assert publicar["if"] == "github.event_name == 'push' && github.ref == 'refs/heads/main'"
    assert publicar["needs"] == "comprobar"


def test_spec0019_e2_publicar_no_construye() -> None:
    trabajos = _flujo("publicar.yml")["jobs"]
    assert "docker build" not in _pasos(trabajos["publicar"])
    assert "docker save agentguard" in _pasos(trabajos["comprobar"])
    assert "docker load" in _pasos(trabajos["publicar"])


def test_spec0019_rf05_main_se_mueve_despues_de_atestar() -> None:
    pasos = _pasos(_flujo("publicar.yml")["jobs"]["publicar"])
    assert pasos.index("subir agentguard") < pasos.index("actions/attest@")
    assert pasos.index("actions/attest@") < pasos.index("mover-main")


def test_spec0019_rf03_toda_accion_va_fijada_por_sha() -> None:
    usos = [
        paso["uses"]
        for archivo in sorted(FLUJOS.glob("*.yml"))
        for trabajo in _flujo(archivo.name)["jobs"].values()
        for paso in trabajo["steps"]
        if "uses" in paso
    ]
    assert usos
    assert [u for u in usos if not re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", u)] == []


def test_spec0019_e3_un_solo_criterio_de_trivy() -> None:
    for nombre, trabajo in (("ci.yml", "imagen"), ("publicar.yml", "comprobar")):
        assert "despliegue/trivy.sh" in _pasos(_flujo(nombre)["jobs"][trabajo])
        assert "aquasec/trivy" not in (FLUJOS / nombre).read_text(encoding="utf-8")


# --- El guion ---

DOBLE_CURL = r"""
import json, os, sys
estado = json.load(open(os.environ["DOBLE_ESTADO"]))
argumentos = sys.argv[1:]
sys.stdin.read()
url = argumentos[-1]
salida = argumentos[argumentos.index("-o") + 1]
if "/token?" in url:
    open(salida, "w").write('{"token": "de-registro"}')
    print(estado.get("http_token", 200), end="")
    sys.exit(0)
etiqueta = url.rsplit("/", 1)[1]
if estado.get("http_manifiesto"):
    print(estado["http_manifiesto"], end="")
elif etiqueta in estado["etiquetas"]:
    open(salida, "w", newline="").write(
        f"HTTP/2 200\r\nDocker-Content-Digest: {estado['etiquetas'][etiqueta]}\r\n\r\n"
    )
    print(200, end="")
else:
    print(404, end="")
"""

DOBLE_DOCKER = r"""
import json, os, sys
ruta = os.environ["DOBLE_ESTADO"]
estado = json.load(open(ruta))
argumentos = sys.argv[1:]
estado["docker"].append(argumentos)
if argumentos[0] == "login":
    sys.stdin.read()
elif argumentos[0] == "push":
    estado["etiquetas"][argumentos[1].rsplit(":", 1)[1]] = estado["digest_al_subir"]
elif argumentos[:3] == ["buildx", "imagetools", "create"]:
    digest = argumentos[-1].split("@", 1)[1]
    estado["etiquetas"]["main"] = estado.get("digest_al_mover") or digest
json.dump(estado, open(ruta, "w"))
"""

DOBLE_GH = r"""
import json, os, sys
print(json.load(open(os.environ["DOBLE_ESTADO"]))["punta"])
"""

con_bash = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None,
    reason="publicar.sh corre en Linux (CI): los dobles son ejecutables con shebang",
)


class Escenario:
    def __init__(self, carpeta: Path, **estado: Any) -> None:
        self.ruta = carpeta / "estado.json"
        self.salidas = carpeta / "salidas.txt"
        base = {
            "etiquetas": {},
            "docker": [],
            "punta": COMMIT,
            "digest_al_subir": DIGEST_NUEVO,
        }
        self.ruta.write_text(json.dumps(base | estado))
        dobles = carpeta / "bin"
        dobles.mkdir()
        for nombre, codigo in (("curl", DOBLE_CURL), ("docker", DOBLE_DOCKER), ("gh", DOBLE_GH)):
            doble = dobles / nombre
            doble.write_text(f"#!{sys.executable}\n{codigo}")
            doble.chmod(0o755)
        self.entorno = {
            "PATH": f"{dobles}{os.pathsep}{os.environ['PATH']}",
            "DOBLE_ESTADO": str(self.ruta),
            "GITHUB_OUTPUT": str(self.salidas),
            "GITHUB_REPOSITORY": "Alex-mk2/AgentGuard",
            "GITHUB_SHA": COMMIT,
            "GITHUB_ACTOR": "alguien",
            "GH_TOKEN": "token-de-la-corrida",
        }

    def correr(self, *argumentos: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(GUION), *argumentos],
            env=self.entorno,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    @property
    def estado(self) -> dict[str, Any]:
        datos = json.loads(self.ruta.read_text())
        assert isinstance(datos, dict)
        return datos

    def ordenes(self) -> list[str]:
        return [orden[0] for orden in self.estado["docker"]]


@con_bash
def test_spec0019_e1_sube_el_commit_y_entrega_el_digest(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    resultado = escenario.correr("subir", "agentguard")
    assert resultado.returncode == 0, resultado.stderr
    assert escenario.estado["etiquetas"] == {f"sha-{COMMIT}": DIGEST_NUEVO}
    assert escenario.salidas.read_text().splitlines() == [
        "imagen=ghcr.io/alex-mk2/agentguard",
        f"digest={DIGEST_NUEVO}",
    ]
    # El token entra por la entrada estándar, nunca como argumento.
    assert "token-de-la-corrida" not in json.dumps(escenario.estado["docker"])


@con_bash
def test_spec0019_rf04_no_sobrescribe_un_commit_publicado(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path, etiquetas={f"sha-{COMMIT}": DIGEST_VIEJO})
    resultado = escenario.correr("subir", "agentguard")
    assert resultado.returncode == 0, resultado.stderr
    assert "push" not in escenario.ordenes()
    assert f"digest={DIGEST_VIEJO}" in escenario.salidas.read_text()


@con_bash
@pytest.mark.parametrize("fallo", [{"http_manifiesto": 500}, {"http_token": 403}])
def test_spec0019_rf04_ante_la_duda_no_sube(tmp_path: Path, fallo: dict[str, int]) -> None:
    escenario = Escenario(tmp_path, **fallo)
    resultado = escenario.correr("subir", "agentguard")
    assert resultado.returncode != 0
    assert "push" not in escenario.ordenes()


@con_bash
def test_spec0019_e1_mueve_main_desde_la_punta(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path, etiquetas={"main": DIGEST_VIEJO})
    resultado = escenario.correr("mover-main", DIGEST_NUEVO)
    assert resultado.returncode == 0, resultado.stderr
    assert escenario.estado["etiquetas"]["main"] == DIGEST_NUEVO
    assert "--prefer-index=false" in escenario.estado["docker"][-1]


@con_bash
def test_spec0019_rf04_una_corrida_atrasada_no_mueve_main(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path, etiquetas={"main": DIGEST_VIEJO}, punta=OTRO_COMMIT)
    resultado = escenario.correr("mover-main", DIGEST_NUEVO)
    assert resultado.returncode == 0, resultado.stderr
    assert escenario.estado["etiquetas"]["main"] == DIGEST_VIEJO
    assert escenario.ordenes() == []


@con_bash
def test_spec0019_rf05_falla_si_main_queda_con_otro_digest(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path, digest_al_mover="sha256:" + "3" * 64)
    resultado = escenario.correr("mover-main", DIGEST_NUEVO)
    assert resultado.returncode != 0
