"""SPEC-0010 H1, H2, H5: el proceso principal con el broker aparte. Aquí no hay ningún secreto;
si el broker no responde, las acciones dan 503 y el resto sigue. Sin red ni puertos."""

import ast
import gc
import sys
import types
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import Settings
from app.main import crear_app
from app.secretos import EjecutorRemoto
from tests.broker_util import TOKEN_SERVICIO, URL_BROKER, app_broker, separar
from tests.dobles.dependencias import DobleDependencia
from tests.dobles.sesiones import AlmacenSesionesMemoria
from tests.egresos_util import ResolutorFalso, escribir_egresos
from tests.identidad_util import APROBADOR, identidad_de_prueba
from tests.secretos_util import (
    CONFIG,
    ECO_KEY,
    SECRETO,
    TOKEN_SOPORTE,
    ApiFalsa,
    config,
    entorno,
    escribir,
)

APP = Path(__file__).resolve().parents[1] / "app"
RUTA = "/api/v1/secretos/acciones/github.crear_issue"
PARAMETROS = {"parametros": {"owner": "acme", "repo": "web", "titulo": "Falla el login"}}
SOPORTE = {"Authorization": f"Bearer {TOKEN_SOPORTE}"}
ESTADO = "/api/v1/secretos/estado"


def caido(_: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("sin conexión", request=_)


def armar(
    settings: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    api: ApiFalsa,
    *,
    broker: httpx.AsyncBaseTransport | Callable[[httpx.Request], httpx.Response] | None = None,
    datos_broker: dict[str, Any] | None = None,
    entorno_principal: dict[str, str] | None = None,
    url: str = URL_BROKER,
) -> FastAPI:
    """Proceso principal en modo aparte. `broker`: un transporte propio (p. ej. caído); sin él,
    el broker de verdad, en la misma prueba."""
    ajustes = settings.model_copy(
        update={
            "secretos_config": escribir(tmp_path, CONFIG),
            "egresos_config": escribir_egresos(tmp_path),
            "secretos_broker_url": url,
        }
    )
    principal, del_broker = separar(entorno())
    if callable(broker) and not isinstance(broker, httpx.AsyncBaseTransport):
        transporte: httpx.AsyncBaseTransport = httpx.MockTransport(broker)
    elif broker is not None:
        transporte = broker
    else:
        carpeta = tmp_path / "broker"
        carpeta.mkdir()
        ajustes_broker = ajustes.model_copy(
            update={"secretos_config": escribir(carpeta, datos_broker or CONFIG)}
        )
        transporte = httpx.ASGITransport(
            app=app_broker(ajustes_broker, del_broker, api.transporte, ResolutorFalso())
        )
    return crear_app(
        ajustes,
        [postgres],
        entorno=entorno_principal if entorno_principal is not None else principal,
        transporte_saliente=api.transporte,
        resolutor=ResolutorFalso(),
        identidad=identidad_de_prueba(),
        sesiones=AlmacenSesionesMemoria(),
        transporte_interno=transporte,
    )


@pytest.fixture
def api() -> ApiFalsa:
    return ApiFalsa()


@pytest.fixture
def cliente(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path, api: ApiFalsa
) -> Iterator[TestClient]:
    with TestClient(armar(settings_prueba, postgres, tmp_path, api)) as cliente:
        yield cliente


def secretos_alcanzables(raiz: object) -> list[SecretStr]:
    """Recorre lo alcanzable desde `raiz` sin entrar a módulos ni clases (que llevarían a todo el
    intérprete, incluidas otras pruebas)."""
    modulos = {id(m.__dict__) for m in list(sys.modules.values()) if m is not None}
    vistos: set[int] = set()
    pendientes = [raiz]
    hallados: list[SecretStr] = []
    while pendientes:
        objeto = pendientes.pop()
        if id(objeto) in vistos or isinstance(objeto, types.ModuleType | type):
            continue
        vistos.add(id(objeto))
        if id(objeto) in modulos:
            continue
        if isinstance(objeto, SecretStr):
            hallados.append(objeto)
        pendientes.extend(gc.get_referents(objeto))
    return hallados


# --- E2, RF-02: ningún secreto en el proceso principal ---------------------------------------


def test_spec0010_rf02_sin_secretos_alcanzables_desde_la_app(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path, api: ApiFalsa
) -> None:
    """Incluso si los secretos llegan por error al proceso principal (E2)."""
    app = armar(
        settings_prueba,
        postgres,
        tmp_path,
        api,
        broker=caido,
        entorno_principal={**entorno(), "AGENTGUARD_BROKER_TOKEN": TOKEN_SERVICIO},
    )
    hallados = [s for s in secretos_alcanzables(app) if s.get_secret_value() in (SECRETO, ECO_KEY)]
    assert hallados == []


def test_spec0010_rf02_control_en_modo_integrado_si_los_hay(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path
) -> None:
    """Control de la prueba anterior: el recorrido sí los encuentra cuando están."""
    ajustes = settings_prueba.model_copy(update={"secretos_config": escribir(tmp_path, CONFIG)})
    app = crear_app(
        ajustes,
        [postgres],
        entorno=entorno(),
        identidad=identidad_de_prueba(),
        sesiones=AlmacenSesionesMemoria(),
    )
    valores = {s.get_secret_value() for s in secretos_alcanzables(app)}
    assert {SECRETO, ECO_KEY} <= valores


def test_spec0010_e2_secretos_en_el_principal_se_descartan_y_avisan(
    settings_prueba: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    api: ApiFalsa,
    caplog: pytest.LogCaptureFixture,
) -> None:
    variables = {**entorno(), "AGENTGUARD_BROKER_TOKEN": TOKEN_SERVICIO}
    app = armar(settings_prueba, postgres, tmp_path, api, entorno_principal=variables)
    assert not any(k.startswith("AGENTGUARD_SECRETO_") for k in variables)
    with TestClient(app) as cliente:
        estado = cliente.get(ESTADO, headers=APROBADOR).json()
        respuesta = cliente.post(RUTA, json=PARAMETROS, headers=SOPORTE)
    assert any("Hay secretos en el proceso principal" in a for a in estado["avisos"])
    assert "eco_key" in " ".join(estado["avisos"])
    assert SECRETO not in str(estado) and SECRETO not in caplog.text
    assert "AGENTGUARD_SECRETO_GITHUB_TOKEN" in caplog.text  # el nombre sí, para encontrarla
    # La acción igual funciona: la hace el broker con su secreto.
    assert respuesta.status_code == 200
    assert api.recibidas[0].headers["authorization"] == f"Bearer {SECRETO}"


# --- E5: para el agente nada cambia -----------------------------------------------------------


def test_spec0010_e5_la_accion_la_envia_el_broker(cliente: TestClient, api: ApiFalsa) -> None:
    respuesta = cliente.post(RUTA, json=PARAMETROS, headers=SOPORTE)
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["estado"] == 201
    assert respuesta.json()["cuerpo"] == {"number": 42}
    assert api.recibidas[0].headers["authorization"] == f"Bearer {SECRETO}"


def test_spec0010_e11_el_429_del_broker_llega_al_agente(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path, api: ApiFalsa
) -> None:
    app = armar(
        settings_prueba,
        postgres,
        tmp_path,
        api,
        datos_broker=config(broker={"max_por_minuto": 1}),
    )
    with TestClient(app) as cliente:
        cliente.post(
            "/api/v1/secretos/acciones/eco.query", json={"parametros": {"q": "a"}}, headers=SOPORTE
        )
        segunda = cliente.post(
            "/api/v1/secretos/acciones/eco.query", json={"parametros": {"q": "b"}}, headers=SOPORTE
        )
    assert segunda.status_code == 429
    assert segunda.json() == {"detail": "Límite de peticiones por minuto"}
    assert 1 <= int(segunda.headers["retry-after"]) <= 60


# --- E6, E7: broker caído ---------------------------------------------------------------------


def test_spec0010_e6_broker_caido_503_sin_la_url(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path, api: ApiFalsa
) -> None:
    app = armar(settings_prueba, postgres, tmp_path, api, broker=caido)
    with TestClient(app, raise_server_exceptions=False) as cliente:
        accion = cliente.post(RUTA, json=PARAMETROS, headers=SOPORTE)
        triada = cliente.post("/api/v1/triada/analisis", json={"tools": [{"name": "run_sql"}]})
        vivo = cliente.get("/api/v1/health")
        dependencias = cliente.get("/api/v1/health/dependencias")
        estado = cliente.get(ESTADO, headers=APROBADOR)
    assert accion.status_code == 503
    assert accion.json() == {"detail": "Secret Broker no disponible"}
    assert "broker-prueba" not in accion.text
    assert triada.status_code == 200  # el resto sigue
    assert vivo.status_code == 200  # E7: /health no consulta al broker
    assert dependencias.status_code == 503
    assert dependencias.json()["dependencias"] == {"postgres": "ok", "broker": "caida"}
    assert estado.status_code == 200
    assert estado.json()["broker"] == {"alcanzable": False, "error": "Secret Broker no disponible"}
    assert api.recibidas == []


def test_spec0010_e7_dependencias_ok_con_el_broker(cliente: TestClient) -> None:
    respuesta = cliente.get("/api/v1/health/dependencias")
    assert respuesta.status_code == 200
    assert respuesta.json()["dependencias"] == {"postgres": "ok", "broker": "ok"}


@pytest.mark.parametrize(
    ("variables", "url", "motivo"),
    [
        ({}, URL_BROKER, "AGENTGUARD_BROKER_TOKEN no está definido"),
        ({"AGENTGUARD_BROKER_TOKEN": "corto"}, URL_BROKER, "AGENTGUARD_BROKER_TOKEN inválido"),
        ({"AGENTGUARD_BROKER_TOKEN": TOKEN_SERVICIO}, "ftp://broker", "SECRETOS_BROKER_URL"),
        (
            {"AGENTGUARD_BROKER_TOKEN": TOKEN_SERVICIO},
            "http://usuario:clave@broker",
            "SECRETOS_BROKER_URL",
        ),
    ],
)
def test_spec0010_canal_mal_configurado_falla_cerrado(
    settings_prueba: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    api: ApiFalsa,
    variables: dict[str, str],
    url: str,
    motivo: str,
) -> None:
    principal, _ = separar(entorno())
    del principal["AGENTGUARD_BROKER_TOKEN"]
    app = armar(
        settings_prueba,
        postgres,
        tmp_path,
        api,
        entorno_principal={**principal, **variables},
        url=url,
    )
    with TestClient(app) as cliente:
        accion = cliente.post(RUTA, json=PARAMETROS, headers=SOPORTE)
        estado = cliente.get(ESTADO, headers=APROBADOR).json()
    assert accion.status_code == 503
    assert motivo in estado["broker"]["error"]
    assert "clave" not in estado["broker"]["error"]
    assert api.recibidas == []


# --- E17 y caso borde: estado y configuraciones que no coinciden ------------------------------


def test_spec0010_e17_estado_en_modo_aparte(cliente: TestClient) -> None:
    estado = cliente.get(ESTADO, headers=APROBADOR).json()
    assert estado["modo"] == "aparte"
    assert estado["broker"] == {"alcanzable": True, "error": None}
    assert {s["nombre"]: s["cargado"] for s in estado["secretos"]} == {
        "eco_key": True,
        "github_token": True,
    }
    assert not any("Credenciales en el proceso principal" in a for a in estado["avisos"])
    assert SECRETO not in str(estado)


def test_spec0010_e4_estado_en_modo_integrado(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path
) -> None:
    ajustes = settings_prueba.model_copy(update={"secretos_config": escribir(tmp_path, CONFIG)})
    app = crear_app(
        ajustes,
        [postgres],
        entorno=entorno(),
        identidad=identidad_de_prueba(),
        sesiones=AlmacenSesionesMemoria(),
    )
    with TestClient(app) as cliente:
        estado = cliente.get(ESTADO, headers=APROBADOR).json()
    assert estado["modo"] == "integrado"
    assert estado["broker"] is None
    assert any("Credenciales en el proceso principal" in a for a in estado["avisos"])


def test_spec0010_configuraciones_que_no_coinciden(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path, api: ApiFalsa
) -> None:
    solo_eco = config(
        acciones=[a for a in CONFIG["acciones"] if a["id"] == "eco.query"],
        agentes=[{"id": "soporte", "acciones": ["eco.query"]}],
    )
    app = armar(settings_prueba, postgres, tmp_path, api, datos_broker=solo_eco)
    with TestClient(app) as cliente:
        estado = cliente.get(ESTADO, headers=APROBADOR).json()
        accion = cliente.post(RUTA, json=PARAMETROS, headers=SOPORTE)
    assert any("no coincide con la del broker: github.crear_issue" in a for a in estado["avisos"])
    assert accion.status_code == 503
    assert accion.json() == {"detail": "La acción no está disponible"}
    assert api.recibidas == []


def test_spec0010_el_ejecutor_es_remoto(cliente: TestClient) -> None:
    app: Any = cliente.app
    assert isinstance(app.state.broker.ejecutor, EjecutorRemoto)


# --- RF-01: nadie importa el broker -----------------------------------------------------------


def test_spec0010_rf01_nadie_importa_app_broker() -> None:
    infractores = []
    for archivo in APP.rglob("*.py"):
        if (APP / "broker") in archivo.parents:
            continue
        for nodo in ast.walk(ast.parse(archivo.read_text(encoding="utf-8"))):
            modulos = (
                [alias.name for alias in nodo.names]
                if isinstance(nodo, ast.Import)
                else [nodo.module or ""]
                if isinstance(nodo, ast.ImportFrom)
                else []
            )
            if any(m == "app.broker" or m.startswith("app.broker.") for m in modulos):
                infractores.append(str(archivo.relative_to(APP)))
    assert infractores == []
