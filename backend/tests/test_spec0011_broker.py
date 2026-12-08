"""SPEC-0011 en el broker aparte: `SECRETOS_FUENTE=vault` de punta a punta, con el gestor falso y la
API externa simulada. Sin red y sin puertos."""

import base64
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.broker import ConfigBroker, crear_app_broker
from tests.broker_util import TOKEN_SERVICIO, URL_CANAL
from tests.egresos_util import ResolutorFalso, escribir_egresos
from tests.secretos_util import CONFIG, ECO_KEY, SECRETO, ApiFalsa, escribir
from tests.vault_util import (
    ROLE_ID,
    SECRET_ID,
    VALOR_ECO,
    VALOR_GITHUB,
    GestorFalso,
    escribir_vault,
)

ACCION = "/interno/v1/acciones/github.crear_issue"
CON_TOKEN = {"Authorization": f"Bearer {TOKEN_SERVICIO}"}
PEDIDO: dict[str, Any] = {
    "agente": "soporte",
    "parametros": {"owner": "acme", "repo": "web", "titulo": "Falla el login"},
}


def entorno_vault(**extra: str) -> dict[str, str]:
    base = {
        "AGENTGUARD_BROKER_TOKEN": TOKEN_SERVICIO,
        "AGENTGUARD_VAULT_ROLE_ID": ROLE_ID,
        "AGENTGUARD_VAULT_SECRET_ID": SECRET_ID,
    }
    base.update(extra)
    return base


def armar(
    tmp_path: Path,
    api: ApiFalsa,
    gestor: GestorFalso,
    entorno: dict[str, str] | None = None,
    vault: dict[str, Any] | str | None = None,
    con_vault: bool = True,
) -> TestClient:
    ajustes = ConfigBroker(
        secretos_config=escribir(tmp_path, CONFIG),
        egresos_config=escribir_egresos(tmp_path),
        secretos_fuente="vault",
        secretos_vault_config=escribir_vault(tmp_path, vault) if con_vault else None,
    )
    app = crear_app_broker(
        ajustes,
        entorno if entorno is not None else entorno_vault(),
        api.transporte,
        ResolutorFalso(),
        gestor.transporte,
    )
    return TestClient(app, raise_server_exceptions=False, base_url=URL_CANAL)


@pytest.fixture
def api() -> ApiFalsa:
    return ApiFalsa()


@pytest.fixture
def gestor() -> GestorFalso:
    return GestorFalso()


def test_spec0011_e1_la_accion_usa_el_valor_del_gestor(
    tmp_path: Path, api: ApiFalsa, gestor: GestorFalso
) -> None:
    with armar(tmp_path, api, gestor) as broker:
        respuesta = broker.post(ACCION, json=PEDIDO, headers=CON_TOKEN)
    assert respuesta.status_code == 200, respuesta.text
    assert api.recibidas[0].headers["authorization"] == f"Bearer {VALOR_GITHUB}"


def test_spec0011_e1_ignora_y_retira_los_secretos_del_entorno(
    tmp_path: Path, api: ApiFalsa, gestor: GestorFalso, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    entorno = entorno_vault(AGENTGUARD_SECRETO_GITHUB_TOKEN=SECRETO)
    with armar(tmp_path, api, gestor, entorno) as broker:
        broker.post(ACCION, json=PEDIDO, headers=CON_TOKEN)
        estado = broker.get("/interno/v1/estado", headers=CON_TOKEN).json()
    assert api.recibidas[0].headers["authorization"] == f"Bearer {VALOR_GITHUB}"
    assert not any(k.startswith(("AGENTGUARD_SECRETO_", "AGENTGUARD_VAULT_")) for k in entorno)
    assert estado["fuente"]["ignorados"] == ["github_token"]
    assert SECRETO not in caplog.text


def test_spec0011_e11_estado_con_la_fuente_sin_rutas(
    tmp_path: Path, api: ApiFalsa, gestor: GestorFalso
) -> None:
    vault = {
        "url": "https://gestor.interno:8200",
        "mount": "agentguard",
        "rutas": {"eco_key": {"ruta": "ruta/privada"}},
    }
    gestor.kv["ruta/privada"] = {"valor": VALOR_ECO}
    with armar(tmp_path, api, gestor, vault=vault) as broker:
        respuesta = broker.get("/interno/v1/estado", headers=CON_TOKEN)
    datos = respuesta.json()
    assert datos["secretos"] == ["eco_key", "github_token"]
    fuente = datos["fuente"]
    assert fuente["tipo"] == "vault" and fuente["alcanzable"] is True
    assert set(fuente["lecturas"]) == {"eco_key", "github_token"}
    assert fuente["no_leidos"] == []
    assert "ruta/privada" not in respuesta.text and VALOR_ECO not in respuesta.text


def test_spec0011_e7_e9_gestor_caido_al_arrancar(
    tmp_path: Path, api: ApiFalsa, gestor: GestorFalso
) -> None:
    gestor.caido = True
    with armar(tmp_path, api, gestor) as broker:
        accion = broker.post(ACCION, json=PEDIDO, headers=CON_TOKEN)
        filtrar = broker.post(
            "/interno/v1/filtrar",
            json={"operacion": "contiene", "textos": ["hola"]},
            headers=CON_TOKEN,
        )
        estado = broker.get("/interno/v1/estado", headers=CON_TOKEN).json()
    assert accion.status_code == 503 and accion.json()["codigo"] == "sin_secreto"
    assert filtrar.status_code == 200 and filtrar.json() == {"contiene": False}
    assert estado["fuente"]["alcanzable"] is False
    assert estado["fuente"]["no_leidos"] == ["eco_key", "github_token"]
    assert api.recibidas == []


@pytest.mark.parametrize(
    ("entorno", "vault", "con_vault"),
    [
        (entorno_vault(AGENTGUARD_VAULT_SECRET_ID=""), None, True),
        (entorno_vault(), None, False),
        (entorno_vault(), {"url": "http://gestor.interno:8200", "mount": "agentguard"}, True),
        (entorno_vault(), "no es json", True),
    ],
)
def test_spec0011_p03_configuracion_invalida_no_cae_al_entorno(
    tmp_path: Path,
    api: ApiFalsa,
    gestor: GestorFalso,
    entorno: dict[str, str],
    vault: Any,
    con_vault: bool,
) -> None:
    entorno = {**entorno, "AGENTGUARD_SECRETO_GITHUB_TOKEN": SECRETO}
    with armar(tmp_path, api, gestor, entorno, vault, con_vault) as broker:
        accion = broker.post(ACCION, json=PEDIDO, headers=CON_TOKEN)
        estado = broker.get("/interno/v1/estado", headers=CON_TOKEN).json()
    assert accion.status_code == 503  # nunca usa el secreto del entorno
    assert api.recibidas == []
    assert estado["secretos"] == []
    assert estado["fuente"]["tipo"] == "vault" and estado["fuente"]["error"]
    assert SECRETO not in str(estado)


def test_spec0011_e6_tras_rotar_el_valor_viejo_se_limpia_de_la_respuesta(
    tmp_path: Path, gestor: GestorFalso
) -> None:
    api = ApiFalsa(lambda _: httpx.Response(200, json={"eco": VALOR_GITHUB}))
    vault = {"url": "https://gestor.interno:8200", "mount": "agentguard", "ttl_s": 10}
    with armar(tmp_path, api, gestor, vault=vault) as broker:
        gestor.kv["github_token"] = {"valor": "valor-nuevo-tras-rotar-0006"}  # gitleaks:allow
        app = broker.app
        fuente = app.state.fuente_secretos  # type: ignore[attr-defined]
        for entrada in fuente._entradas.values():
            entrada.leido_en = -1e9  # caché vencida
        respuesta = broker.post(ACCION, json=PEDIDO, headers=CON_TOKEN)
    assert api.recibidas[0].headers["authorization"] == "Bearer valor-nuevo-tras-rotar-0006"
    datos = respuesta.json()
    assert datos["limpiado"] is True
    assert VALOR_GITHUB.encode() not in base64.b64decode(datos["cuerpo_base64"])


def test_spec0011_la_fuente_de_entorno_sigue_por_defecto(tmp_path: Path, api: ApiFalsa) -> None:
    ajustes = ConfigBroker(
        secretos_config=escribir(tmp_path, CONFIG), egresos_config=escribir_egresos(tmp_path)
    )
    assert ajustes.secretos_fuente == "entorno"
    entorno = {
        "AGENTGUARD_BROKER_TOKEN": TOKEN_SERVICIO,
        "AGENTGUARD_SECRETO_GITHUB_TOKEN": SECRETO,
        "AGENTGUARD_SECRETO_ECO_KEY": ECO_KEY,
    }
    app = crear_app_broker(ajustes, entorno, api.transporte, ResolutorFalso())
    with TestClient(app, base_url=URL_CANAL) as b:
        estado = b.get("/interno/v1/estado", headers=CON_TOKEN).json()
    assert estado["fuente"]["tipo"] == "entorno"
    assert estado["secretos"] == ["eco_key", "github_token"]
