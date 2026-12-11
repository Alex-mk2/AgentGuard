"""SPEC-0018: el aviso de una solicitud trae un enlace a ella (sin red ni base)."""

import json
from pathlib import Path

import pytest

from app.aprobacion.config import (
    ConfiguracionAprobacion,
    ConfiguracionAprobacionInvalida,
    cargar_configuracion,
)

# --- RF-01: `url_dashboard`


@pytest.mark.parametrize(
    ("escrita", "guardada"),
    [
        ("https://agentguard.ejemplo.com", "https://agentguard.ejemplo.com"),
        ("https://agentguard.ejemplo.com/", "https://agentguard.ejemplo.com"),
        ("https://agentguard.ejemplo.com:8443/panel/", "https://agentguard.ejemplo.com:8443/panel"),
        ("http://localhost:8000", "http://localhost:8000"),
        ("http://127.0.0.1:8000", "http://127.0.0.1:8000"),
        ("http://192.168.1.5", "http://192.168.1.5"),
        ("http://[::1]:8000", "http://[::1]:8000"),
        ("http://dashboard", "http://dashboard"),
        ("http://agentguard:8000", "http://agentguard:8000"),
    ],
)
def test_spec0018_rf01_url_dashboard_valida(escrita: str, guardada: str) -> None:
    config = ConfiguracionAprobacion(url_dashboard=escrita)
    assert config.url_dashboard == guardada


def test_spec0018_rf01_sin_url_dashboard_no_hay_enlace() -> None:
    assert ConfiguracionAprobacion().url_dashboard is None
    assert ConfiguracionAprobacion(url_dashboard=None).url_dashboard is None


@pytest.mark.parametrize(
    "escrita",
    [
        "http://agentguard.ejemplo.com",  # http hacia un dominio
        "http://8.8.8.8",  # http hacia una IP pública
        "ftp://agentguard.ejemplo.com",
        "agentguard.ejemplo.com",  # sin esquema
        "https://",  # sin host
        "https://usuario:clave@agentguard.ejemplo.com",
        "https://usuario@agentguard.ejemplo.com",
        "https://agentguard.ejemplo.com?x=1",
        "https://agentguard.ejemplo.com/?",
        "https://agentguard.ejemplo.com#frag",
        "https://agentguard.ejemplo.com/#",
        "https://agentguard.ejemplo.com:no",  # puerto que no es número
        "https://agentguard .ejemplo.com",  # espacio
        "https://agentguard.ejemplo.com/\npanel",  # salto de línea
        "https://agentguard.ejemplo.com/ñ",  # no ASCII
        "https://agentguard.ejemplo.com/" + "a" * 200,  # largo de más
        "",
    ],
)
def test_spec0018_rf01_url_dashboard_invalida(escrita: str) -> None:
    with pytest.raises(ValueError, match="url_dashboard"):
        ConfiguracionAprobacion(url_dashboard=escrita)


def test_spec0018_rf01_el_limite_de_largo_es_200() -> None:
    base = "https://a.ejemplo.com/"
    assert ConfiguracionAprobacion(url_dashboard=base + "a" * (200 - len(base))).url_dashboard
    with pytest.raises(ValueError, match="url_dashboard"):
        ConfiguracionAprobacion(url_dashboard=base + "a" * (201 - len(base)))


def test_spec0018_rf01_una_url_invalida_deja_la_configuracion_invalida(tmp_path: Path) -> None:
    ruta = tmp_path / "aprobacion.json"
    secreto = "valor-que-no-se-refleja"
    ruta.write_text(
        json.dumps({"url_dashboard": f"http://{secreto}.ejemplo.com"}), encoding="utf-8"
    )
    with pytest.raises(ConfiguracionAprobacionInvalida) as error:
        cargar_configuracion(ruta)
    assert "url_dashboard" in str(error.value)
    assert secreto not in str(error.value)

    ruta.write_text(json.dumps({"url_dashboard": "https://agentguard.ejemplo.com/"}), "utf-8")
    assert cargar_configuracion(ruta).url_dashboard == "https://agentguard.ejemplo.com"
