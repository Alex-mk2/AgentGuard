"""SPEC-0020: escaneo programado de la imagen publicada.

Las garantías del workflow (quién escribe, cuándo, qué se escanea) y la lógica de `escanear.sh` y
`avisar.sh`, que corren de verdad contra dobles de `docker` y `gh`.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

RAIZ = Path(__file__).resolve().parents[2]
FLUJO = RAIZ / ".github" / "workflows" / "escanear.yml"
ESCANEAR = RAIZ / "despliegue" / "escaneo" / "escanear.sh"
AVISAR = RAIZ / "despliegue" / "escaneo" / "avisar.sh"
TRIVY = RAIZ / "despliegue" / "trivy.sh"

PUBLICADA = "ghcr.io/alex-mk2/agentguard:main"
DIGEST = "sha256:" + "a" * 64
COMMIT = "c" * 40


def _flujo() -> dict[Any, Any]:
    datos = yaml.safe_load(FLUJO.read_text(encoding="utf-8"))
    assert isinstance(datos, dict)
    return datos


def _pasos(trabajo: dict[str, Any]) -> str:
    return "\n".join(str(p.get("run", "")) + str(p.get("uses", "")) for p in trabajo["steps"])


# --- El workflow ---


def test_spec0020_rf01_solo_avisar_escribe_y_no_usa_docker() -> None:
    flujo = _flujo()
    assert flujo["permissions"] == {"contents": "read"}
    assert "permissions" not in flujo["jobs"]["escanear"]
    assert flujo["jobs"]["avisar"]["permissions"] == {"contents": "read", "issues": "write"}
    assert "docker" not in _pasos(flujo["jobs"]["avisar"])
    assert "docker" not in AVISAR.read_text(encoding="utf-8")


def test_spec0020_un_pr_escanea_pero_no_avisa() -> None:
    avisar = _flujo()["jobs"]["avisar"]
    assert avisar["if"] == "github.event_name != 'pull_request'"
    assert avisar["needs"] == "escanear"


def test_spec0020_d02_corre_cada_dia_y_a_mano() -> None:
    # PyYAML lee la clave `on` como el booleano True.
    disparadores = _flujo()[True]
    assert disparadores["schedule"] == [{"cron": "23 11 * * *"}]
    assert disparadores["workflow_dispatch"]["inputs"]["imagen"]["default"] == PUBLICADA


def test_spec0020_e2_no_construye_ni_publica() -> None:
    textos = FLUJO.read_text(encoding="utf-8") + ESCANEAR.read_text(encoding="utf-8")
    assert "docker build" not in textos
    assert "docker push" not in textos


def test_spec0020_rf03_usa_el_criterio_comun_de_trivy() -> None:
    assert "../trivy.sh" in ESCANEAR.read_text(encoding="utf-8")
    assert "aquasec/trivy" not in ESCANEAR.read_text(encoding="utf-8")
    assert "aquasec/trivy" not in FLUJO.read_text(encoding="utf-8")


def test_spec0020_e9_la_entrada_no_se_interpola_en_un_guion() -> None:
    for trabajo in _flujo()["jobs"].values():
        for paso in trabajo["steps"]:
            assert "${{" not in str(paso.get("run", ""))


# --- Los guiones ---

DOBLE_DOCKER = r"""
import json, os, sys
ruta = os.environ["DOBLE_ESTADO"]
estado = json.load(open(ruta))
argumentos = sys.argv[1:]
estado["docker"].append(argumentos)
json.dump(estado, open(ruta, "w"))
if argumentos[:2] == ["image", "inspect"]:
    formato = argumentos[argumentos.index("--format") + 1]
    print(estado["repo_digests"] if "RepoDigests" in formato else estado["revision"])
elif argumentos[0] == "run":
    codigo = argumentos[argumentos.index("--exit-code") + 1]
    if estado.get("trivy_falla"):
        sys.exit(1)
    if codigo != "0" and estado.get("vulnerable"):
        print("CVE-2026-0001 HIGH con arreglo")
        sys.exit(int(codigo))
"""

DOBLE_GH = r"""
import json, os, sys
ruta = os.environ["DOBLE_ESTADO"]
estado = json.load(open(ruta))
argumentos = sys.argv[1:]
if estado.get("gh_falla"):
    sys.exit(1)
orden = " ".join(argumentos[:2])
if orden == "issue list":
    print(estado.get("abierto") or "")
else:
    cuerpo = None
    if "--body-file" in argumentos:
        cuerpo = open(argumentos[argumentos.index("--body-file") + 1], encoding="utf-8").read()
    estado["gh"].append({"orden": orden, "argumentos": argumentos, "cuerpo": cuerpo})
    json.dump(estado, open(ruta, "w"))
"""

con_bash = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None,
    reason="los guiones corren en Linux (CI): los dobles son ejecutables con shebang",
)


class Escenario:
    def __init__(self, carpeta: Path, **estado: Any) -> None:
        self.ruta = carpeta / "estado.json"
        self.salidas = carpeta / "salidas.txt"
        self.informe = carpeta / "informe.txt"
        base = {
            "docker": [],
            "gh": [],
            "repo_digests": f"ghcr.io/alex-mk2/agentguard@{DIGEST}",
            "revision": COMMIT,
        }
        self.ruta.write_text(json.dumps(base | estado))
        dobles = carpeta / "bin"
        dobles.mkdir()
        for nombre, codigo in (("docker", DOBLE_DOCKER), ("gh", DOBLE_GH)):
            doble = dobles / nombre
            doble.write_text(f"#!{sys.executable}\n{codigo}")
            doble.chmod(0o755)
        self.entorno = {
            "PATH": f"{dobles}{os.pathsep}{os.environ['PATH']}",
            "DOBLE_ESTADO": str(self.ruta),
            "GITHUB_OUTPUT": str(self.salidas),
            "GITHUB_REPOSITORY": "Alex-mk2/AgentGuard",
            "GITHUB_REPOSITORY_OWNER": "Alex-mk2",
            "GH_TOKEN": "token-de-la-corrida",
            "IMAGEN_PUBLICADA": PUBLICADA,
            "IMAGEN": PUBLICADA,
            "DIGEST": DIGEST,
            "COMMIT": COMMIT,
            "URL_CORRIDA": "https://github.com/Alex-mk2/AgentGuard/actions/runs/1",
        }

    def correr(self, guion: Path, *argumentos: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(guion), *argumentos],
            env=self.entorno,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def escanear(self, imagen: str = PUBLICADA) -> subprocess.CompletedProcess[str]:
        return self.correr(ESCANEAR, imagen, str(self.informe))

    def avisar(self, resultado: str, informe: str = "") -> subprocess.CompletedProcess[str]:
        self.entorno["RESULTADO"] = resultado
        self.informe.write_text(informe, encoding="utf-8")
        return self.correr(AVISAR, str(self.informe))

    def resultado(self) -> dict[str, str]:
        if not self.salidas.exists():
            return {}
        return dict(linea.split("=", 1) for linea in self.salidas.read_text().splitlines())

    @property
    def estado(self) -> dict[str, Any]:
        datos = json.loads(self.ruta.read_text())
        assert isinstance(datos, dict)
        return datos

    def ordenes_gh(self) -> list[str]:
        return [llamada["orden"] for llamada in self.estado["gh"]]


@con_bash
def test_spec0020_e1_e3_imagen_limpia_por_digest(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    corrida = escenario.escanear()
    assert corrida.returncode == 0, corrida.stderr
    assert escenario.resultado() == {
        "resultado": "limpia",
        "imagen": PUBLICADA,
        "digest": DIGEST,
        "commit": COMMIT,
    }
    assert f"ghcr.io/alex-mk2/agentguard@{DIGEST}" in corrida.stdout
    trivy = [orden for orden in escenario.estado["docker"] if orden[0] == "run"]
    assert [orden[-1] for orden in trivy] == [f"ghcr.io/alex-mk2/agentguard@{DIGEST}"] * 2
    # La tabla resumen se quita solo de la lista que va al informe.
    assert ["--table-mode=detailed" in orden for orden in trivy] == [False, True]


@con_bash
def test_spec0020_e1_imagen_vulnerable_deja_el_informe(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path, vulnerable=True)
    corrida = escenario.escanear()
    assert corrida.returncode == 0, corrida.stderr
    assert escenario.resultado()["resultado"] == "vulnerable"
    assert "CVE-2026-0001" in escenario.informe.read_text()


@con_bash
def test_spec0020_e8_sin_poder_escanear_no_hay_resultado(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path, trivy_falla=True)
    corrida = escenario.escanear()
    assert corrida.returncode != 0
    assert escenario.resultado() == {}


@con_bash
def test_spec0020_rf03_trivy_sigue_fallando_con_hallazgos(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path, vulnerable=True)
    assert escenario.correr(TRIVY, "agentguard").returncode == 3
    assert not any("--table-mode=detailed" in orden for orden in escenario.estado["docker"])


@con_bash
@pytest.mark.parametrize("imagen", ["--all-tags", "a b", "x;id", "$(id)", ""])
def test_spec0020_e9_un_nombre_raro_no_llega_a_docker(tmp_path: Path, imagen: str) -> None:
    escenario = Escenario(tmp_path)
    assert escenario.escanear(imagen).returncode != 0
    assert escenario.estado["docker"] == []


@con_bash
def test_spec0020_una_etiqueta_oci_rara_no_llega_al_issue(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path, revision="x`\n@alguien")
    corrida = escenario.escanear()
    assert corrida.returncode == 0, corrida.stderr
    assert escenario.resultado()["commit"] == "desconocido"


@con_bash
def test_spec0020_e5_abre_el_issue_asignado_y_falla(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    corrida = escenario.avisar("vulnerable", "CVE-2026-0001\n")
    assert corrida.returncode == 1, corrida.stderr
    assert escenario.ordenes_gh() == ["label create", "issue create"]
    creado = escenario.estado["gh"][-1]
    argumentos = creado["argumentos"]
    assert argumentos[argumentos.index("--assignee") + 1] == "Alex-mk2"
    assert argumentos[argumentos.index("--label") + 1] == "escaneo-imagen"
    for dato in (DIGEST, COMMIT, "CVE-2026-0001", "actions/runs/1"):
        assert dato in creado["cuerpo"]


@con_bash
def test_spec0020_e6_actualiza_el_mismo_issue(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path, abierto=7)
    corrida = escenario.avisar("vulnerable", "CVE-2026-0002\n")
    assert corrida.returncode == 1, corrida.stderr
    assert escenario.ordenes_gh() == ["label create", "issue edit"]
    assert escenario.estado["gh"][-1]["argumentos"][2] == "7"
    assert "CVE-2026-0002" in escenario.estado["gh"][-1]["cuerpo"]


@con_bash
def test_spec0020_e7_un_escaneo_limpio_cierra_el_issue(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path, abierto=7)
    corrida = escenario.avisar("limpia")
    assert corrida.returncode == 0, corrida.stderr
    assert escenario.ordenes_gh() == ["issue close"]


@con_bash
@pytest.mark.parametrize(
    ("abierto", "imagen"), [(7, "debian:13-slim"), (None, PUBLICADA)], ids=["prueba", "sin-issue"]
)
def test_spec0020_limpia_sin_nada_que_cerrar(
    tmp_path: Path, abierto: int | None, imagen: str
) -> None:
    escenario = Escenario(tmp_path, abierto=abierto)
    escenario.entorno["IMAGEN"] = imagen
    corrida = escenario.avisar("limpia")
    assert corrida.returncode == 0, corrida.stderr
    assert escenario.ordenes_gh() == []


@con_bash
def test_spec0020_e9_una_prueba_se_distingue_en_el_titulo(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.entorno["IMAGEN"] = "debian:11.0-slim"
    escenario.avisar("vulnerable", "CVE-2026-0001\n")
    argumentos = escenario.estado["gh"][-1]["argumentos"]
    assert argumentos[argumentos.index("--title") + 1].startswith("[prueba]")


@con_bash
@pytest.mark.parametrize(("resultado", "fallo"), [("vulnerable", True), ("", False)])
def test_spec0020_e8_ante_la_duda_no_toca_el_issue(
    tmp_path: Path, resultado: str, fallo: bool
) -> None:
    escenario = Escenario(tmp_path, abierto=7, gh_falla=fallo)
    assert escenario.avisar(resultado).returncode != 0
    assert escenario.ordenes_gh() == []


@con_bash
def test_spec0020_un_informe_largo_se_recorta(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.avisar("vulnerable", "│ CVE-2026-0001 │ libejemplo │\n" * 5000)
    cuerpo = escenario.estado["gh"][-1]["cuerpo"]
    assert len(cuerpo.encode()) < 65536
    assert "Informe recortado" in cuerpo
    assert cuerpo.count("~~~~") == 2
