"""SPEC-0016 P-06 y RF-02, el lado de `app`: la configuración TLS va completa o no va. A medias,
las acciones responden 503 con el motivo en `/estado` y no sale nada hacia el broker."""

from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from tests.broker_util import URL_BROKER
from tests.dobles.dependencias import DobleDependencia
from tests.identidad_util import APROBADOR
from tests.secretos_util import ApiFalsa
from tests.test_spec0010_principal import ESTADO, PARAMETROS, RUTA, SOPORTE, armar
from tests.tls_util import arbol

HTTPS = "https://broker:8001"


@pytest.fixture
def certs(tmp_path: Path) -> Path:
    return arbol(tmp_path / "certs")


def _rutas(certs: Path, *cuales: str) -> dict[str, str]:
    todas = {
        "secretos_broker_ca": str(certs / "app" / "ca.pem"),
        "secretos_broker_cert": str(certs / "app" / "cert.pem"),
        "secretos_broker_clave": str(certs / "app" / "clave.pem"),
    }
    return {campo: todas[campo] for campo in (cuales or todas)}


def _armar(
    settings: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    url: str,
    tls: dict[str, str],
    recibidas: list[httpx.Request],
) -> FastAPI:
    def anotar(peticion: httpx.Request) -> httpx.Response:
        recibidas.append(peticion)
        return httpx.Response(200, json={})

    return armar(
        settings.model_copy(update=tls),
        postgres,
        tmp_path,
        ApiFalsa(),
        broker=anotar,
        url=url,
    )


@pytest.mark.parametrize(
    ("url", "presentes", "motivo"),
    [
        (HTTPS, [], "SECRETOS_BROKER_CA, SECRETOS_BROKER_CERT, SECRETOS_BROKER_CLAVE"),
        (HTTPS, ["secretos_broker_ca"], "falta SECRETOS_BROKER_CERT, SECRETOS_BROKER_CLAVE"),
        (
            HTTPS,
            ["secretos_broker_cert", "secretos_broker_clave"],
            "falta SECRETOS_BROKER_CA",
        ),
        (URL_BROKER, ["secretos_broker_ca"], "usa https o quítalas"),
        ("http://broker.ejemplo.cl:8001", [], "http solo hacia localhost"),
    ],
)
def test_spec0016_p06_a_medias_falla_cerrado(
    settings_prueba: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    certs: Path,
    url: str,
    presentes: list[str],
    motivo: str,
) -> None:
    recibidas: list[httpx.Request] = []
    tls = _rutas(certs, *presentes) if presentes else {}
    with TestClient(_armar(settings_prueba, postgres, tmp_path, url, tls, recibidas)) as cliente:
        accion = cliente.post(RUTA, json=PARAMETROS, headers=SOPORTE)
        estado = cliente.get(ESTADO, headers=APROBADOR).json()
    assert accion.status_code == 503
    assert motivo in estado["broker"]["error"]
    assert str(certs) not in str(estado)
    assert recibidas == []


@pytest.mark.parametrize(
    ("archivo", "variable"),
    [
        ("ca.pem", "SECRETOS_BROKER_CA"),
        ("cert.pem", "SECRETOS_BROKER_CERT"),
        ("clave.pem", "SECRETOS_BROKER_CLAVE"),
    ],
)
def test_spec0016_p06_un_archivo_que_no_sirve(
    settings_prueba: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    certs: Path,
    archivo: str,
    variable: str,
) -> None:
    (certs / "app" / archivo).write_text("no es un PEM")
    recibidas: list[httpx.Request] = []
    app = _armar(settings_prueba, postgres, tmp_path, HTTPS, _rutas(certs), recibidas)
    with TestClient(app) as cliente:
        assert cliente.post(RUTA, json=PARAMETROS, headers=SOPORTE).status_code == 503
        error = cliente.get(ESTADO, headers=APROBADOR).json()["broker"]["error"]
    assert variable in error and str(certs) not in error and "no es un PEM" not in str(recibidas)
    assert recibidas == []


def test_spec0016_rf02_completo_va_por_https(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path, certs: Path
) -> None:
    recibidas: list[httpx.Request] = []
    app = _armar(settings_prueba, postgres, tmp_path, HTTPS, _rutas(certs), recibidas)
    with TestClient(app) as cliente:
        cliente.post(RUTA, json=PARAMETROS, headers=SOPORTE)
    assert recibidas and all(p.url.scheme == "https" for p in recibidas)
    ejecutor: Any = app.state.broker.ejecutor
    assert ejecutor.tls is not None and ejecutor.tls.papel == "cliente"
