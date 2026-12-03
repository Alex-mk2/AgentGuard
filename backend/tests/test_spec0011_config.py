"""SPEC-0011 P-02, P-03: la configuración del gestor y su canal (https, sin reflejar valores)."""

from pathlib import Path
from typing import Any

import pytest

from app.egresos import UrlInvalida, validar_url
from app.secretos import ConfiguracionVaultInvalida, cargar_vault
from tests.vault_util import URL, escribir_vault

BASE: dict[str, Any] = {"url": URL, "mount": "agentguard"}


def test_spec0011_p03_valores_por_defecto(tmp_path: Path) -> None:
    config = cargar_vault(escribir_vault(tmp_path, BASE))
    assert config.ttl_s == 300 and config.ca is None
    assert config.ruta("github_token").ruta == "github_token"
    assert config.ruta("github_token").clave == "valor"


def test_spec0011_p03_rutas_explicitas_y_sobrantes(tmp_path: Path) -> None:
    datos = {**BASE, "rutas": {"github_token": {"ruta": "equipo/github", "clave": "token"}}}
    config = cargar_vault(escribir_vault(tmp_path, datos))
    assert config.ruta("github_token").ruta == "equipo/github"
    assert config.sobrantes(frozenset({"eco_key"})) == ["github_token"]


@pytest.mark.parametrize(
    "cambio",
    [
        {"ttl_s": 9},
        {"ttl_s": 3601},
        {"mount": "../sys"},
        {"mount": "/agentguard"},
        {"mount": "a//b"},
        {"mount": "agentguard/"},
        {"mount": "a.b"},
        {"rutas": {"github_token": {"ruta": "../../sys/raw"}}},
        {"rutas": {"Github-Token": {"ruta": "github"}}},
        {"rutas": {"github_token": {"ruta": "ok", "clave": "con espacio"}}},
        {"extra": True},
        {"url": ""},
    ],
)
def test_spec0011_p03_configuracion_invalida(tmp_path: Path, cambio: dict[str, Any]) -> None:
    with pytest.raises(ConfiguracionVaultInvalida) as error:
        cargar_vault(escribir_vault(tmp_path, {**BASE, **cambio}))
    assert "../" not in str(error.value)


@pytest.mark.parametrize("contenido", ["no es json", "{"])
def test_spec0011_p03_json_invalido(tmp_path: Path, contenido: str) -> None:
    with pytest.raises(ConfiguracionVaultInvalida):
        cargar_vault(escribir_vault(tmp_path, contenido))


def test_spec0011_p03_archivo_que_no_existe(tmp_path: Path) -> None:
    with pytest.raises(ConfiguracionVaultInvalida) as error:
        cargar_vault(tmp_path / "privado" / "vault.json")
    assert "privado" not in str(error.value)


# --- E3: https salvo localhost o permiso ----------------------------------------------------


@pytest.mark.parametrize("url", ["http://openbao:8200", "http://10.0.0.5:8200"])
def test_spec0011_e3_http_hacia_otro_host_se_rechaza(url: str) -> None:
    with pytest.raises(UrlInvalida) as error:
        validar_url(url, "vault.url", solo_https=True)
    assert url not in str(error.value)
    assert "vault.url" in str(error.value)


@pytest.mark.parametrize(
    "url", ["https://openbao:8200", "http://localhost:8200", "http://127.0.0.1:8200"]
)
def test_spec0011_e3_https_o_localhost(url: str) -> None:
    assert validar_url(url, "vault.url", solo_https=True) == url


def test_spec0011_e3_http_con_permiso_explicito() -> None:
    url = "http://openbao:8200"
    assert validar_url(url, "vault.url", solo_https=True, http_permitido=True) == url


def test_spec0011_el_canal_al_broker_sigue_aceptando_http() -> None:
    assert validar_url("http://broker:8001") == "http://broker:8001"
