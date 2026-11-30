"""fix/entorno-secretos (SPEC-0003 RF-02, E17): lo sensible no queda en /proc/self/environ y se
puede entregar por archivo (`<VARIABLE>_FILE`)."""

import json
import os
import subprocess  # nosec B404: solo para lanzar el Python de la prueba
import sys
import textwrap
from pathlib import Path

import pytest

from app.arranque import (
    MAX_ARCHIVO,
    VARIABLE_FD,
    es_sensible,
    leer_archivo,
    preparar_entorno,
    separar,
)

SECRETO = "valor-secreto-de-prueba-no-real-0123456789"  # gitleaks:allow
BACKEND = Path(__file__).resolve().parents[1]


def test_es_sensible() -> None:
    for nombre in (
        "AGENTGUARD_SECRETO_GITHUB_TOKEN",
        "AGENTGUARD_AGENTE_SOPORTE",
        "AGENTGUARD_ADMIN_TOKEN",
        "DATABASE_URL",
    ):
        assert es_sensible(nombre)
    for nombre in ("PORT", "SECRETOS_CONFIG", "AGENTGUARD_USER_AGENT", "PATH"):
        assert not es_sensible(nombre)


def test_separar_lo_sensible_y_lo_demas() -> None:
    limpio, sensibles = separar(
        {"PATH": "/usr/bin", "DATABASE_URL": "postgresql://x", "AGENTGUARD_SECRETO_A": SECRETO}
    )
    assert limpio == {"PATH": "/usr/bin"}
    assert sensibles == {"DATABASE_URL": "postgresql://x", "AGENTGUARD_SECRETO_A": SECRETO}


def test_file_se_lee_sin_el_salto_final(tmp_path: Path) -> None:
    archivo = tmp_path / "github_token"
    archivo.write_bytes(SECRETO.encode() + b"\n")
    limpio, sensibles = separar(
        {"AGENTGUARD_SECRETO_GITHUB_TOKEN_FILE": str(archivo), "OTRA_FILE": "/no/importa"}
    )
    assert sensibles == {"AGENTGUARD_SECRETO_GITHUB_TOKEN": SECRETO}
    assert limpio == {"OTRA_FILE": "/no/importa"}  # no es sensible: no se toca
    archivo.write_bytes(SECRETO.encode() + b"\r\n")
    assert leer_archivo("X_FILE", str(archivo)) == SECRETO


def test_variable_y_file_a_la_vez_no_arranca(tmp_path: Path) -> None:
    archivo = tmp_path / "admin"
    archivo.write_text(SECRETO)
    with pytest.raises(SystemExit) as error:
        separar({"AGENTGUARD_ADMIN_TOKEN": SECRETO, "AGENTGUARD_ADMIN_TOKEN_FILE": str(archivo)})
    assert "usa solo una" in str(error.value)
    assert SECRETO not in str(error.value)


@pytest.mark.parametrize("caso", ["no-existe", "directorio", "grande", "binario"])
def test_file_invalido_no_arranca_ni_muestra_ruta_ni_valor(tmp_path: Path, caso: str) -> None:
    ruta = tmp_path / f"ruta-privada-{caso}"
    if caso == "directorio":
        ruta.mkdir()
    elif caso == "grande":
        ruta.write_bytes(b"x" * (MAX_ARCHIVO + 1))
    elif caso == "binario":
        ruta.write_bytes(b"\xff\xfe" + SECRETO.encode())
    with pytest.raises(SystemExit) as error:
        separar({"DATABASE_URL_FILE": str(ruta)})
    mensaje = str(error.value)
    assert mensaje.startswith("DATABASE_URL_FILE: ")
    assert "ruta-privada" not in mensaje and SECRETO not in mensaje


def test_sin_sensibles_no_hace_nada() -> None:
    entorno = {"PATH": "/usr/bin", "PORT": "8000"}
    assert preparar_entorno(entorno, ["no-se-usa"]) == "sin variables sensibles"
    assert entorno == {"PATH": "/usr/bin", "PORT": "8000"}


def test_fuera_de_linux_solo_resuelve_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    archivo = tmp_path / "token"
    archivo.write_text(SECRETO)
    entorno = {"AGENTGUARD_ADMIN_TOKEN_FILE": str(archivo), "DATABASE_URL": "postgresql://x"}
    preparar_entorno(entorno, ["no-se-usa"])
    assert entorno == {"AGENTGUARD_ADMIN_TOKEN": SECRETO, "DATABASE_URL": "postgresql://x"}


def test_fd_invalido_no_arranca() -> None:
    with pytest.raises(SystemExit):
        preparar_entorno({VARIABLE_FD: "no-es-numero"}, ["no-se-usa"])
    with pytest.raises(SystemExit):
        preparar_entorno({VARIABLE_FD: "987"}, ["no-se-usa"])  # fd que no existe


@pytest.mark.skipif(sys.platform != "linux", reason="/proc y memfd solo existen en Linux")
def test_regresion_el_secreto_no_queda_en_proc_self_environ(tmp_path: Path) -> None:
    """La condición exacta del bug: tras arrancar, el valor seguía en /proc/self/environ aunque se
    hubiera borrado de os.environ. Falla si se quita la reejecución de `preparar_entorno`."""
    archivo = tmp_path / "admin"
    archivo.write_text(SECRETO + "\n")
    hijo = textwrap.dedent(
        """
        import json, os, sys
        from app.arranque import VARIABLE_FD, preparar_entorno
        preparar_entorno(os.environ, [sys.executable, sys.argv[0]])
        proc = open("/proc/self/environ", "rb").read()
        print(json.dumps({
            "en_proc": [n for n in ("AGENTGUARD_SECRETO_PRUEBA", "AGENTGUARD_ADMIN_TOKEN")
                        if n.encode() + b"=" in proc],
            "secreto": os.environ.get("AGENTGUARD_SECRETO_PRUEBA"),
            "admin": os.environ.get("AGENTGUARD_ADMIN_TOKEN"),
            "file": "AGENTGUARD_ADMIN_TOKEN_FILE" in os.environ,
            "fd": VARIABLE_FD in os.environ,
            "fds": sorted(os.listdir("/proc/self/fd")),
        }))
        """
    )
    guion = tmp_path / "hijo.py"
    guion.write_text(hijo)
    entorno = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(BACKEND),
        "AGENTGUARD_SECRETO_PRUEBA": SECRETO,
        "AGENTGUARD_ADMIN_TOKEN_FILE": str(archivo),
    }
    salida = subprocess.run(  # nosec B603: argumentos fijos, sin shell
        [sys.executable, str(guion)],
        env=entorno,
        capture_output=True,
        check=True,
        text=True,
        timeout=30,
    )
    resultado = json.loads(salida.stdout)
    assert resultado["en_proc"] == []
    assert resultado["secreto"] == SECRETO  # sigue disponible para el broker
    assert resultado["admin"] == SECRETO  # leído del archivo
    assert resultado["file"] is False and resultado["fd"] is False
    assert resultado["fds"] == ["0", "1", "2", "3"]  # el memfd se cerró (3 es el del listdir)
