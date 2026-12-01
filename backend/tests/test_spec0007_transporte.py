"""SPEC-0007, transporte y protocolo: Streamable HTTP solo con JSON, autenticación, sesión, versión
y errores JSON-RPC. Sin red ni base."""

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import crear_app
from app.mcp.protocolo import (
    ERROR_DE_LECTURA,
    PETICION_INVALIDA,
    ErrorProtocolo,
    Notificacion,
    Peticion,
    RespuestaDelCliente,
    clasificar,
    leer,
    negociar,
)
from tests.dobles.aprobaciones import AlmacenMemoria
from tests.dobles.dependencias import DobleDependencia
from tests.egresos_util import ResolutorFalso
from tests.identidad_util import APROBADOR, identidad_de_prueba
from tests.mcp_util import (
    ACEPTA,
    ESTADO_MCP,
    MCP,
    SESION_MCP,
    VERSION_MCP,
    ClienteMcp,
    iniciar,
    mensaje,
)
from tests.secretos_util import TOKEN_ADMIN, TOKEN_LECTOR, TOKEN_SOPORTE, ApiFalsa, entorno
from tests.test_spec0006_api import armar

SOPORTE = {"Authorization": f"Bearer {TOKEN_SOPORTE}", "Accept": ACEPTA}
MARCA = "valor-que-no-debe-volver-0xC0FFEE"


@pytest.fixture
def api() -> ApiFalsa:
    return ApiFalsa()


@pytest.fixture
def cliente(
    settings_prueba: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    api: ApiFalsa,
    caplog: pytest.LogCaptureFixture,
) -> Iterator[TestClient]:
    caplog.set_level(logging.DEBUG)
    ajustes = settings_prueba.model_copy(update={"mcp_origenes": "https://panel.ejemplo"})
    with armar(ajustes, postgres, tmp_path, api, almacen=AlmacenMemoria()) as cliente:
        yield cliente
    assert MARCA not in caplog.text


# --- protocolo, sin HTTP


def test_spec0007_rf02_clasifica_mensajes() -> None:
    assert clasificar(mensaje("ping")) == Peticion(1, "ping", {})
    assert clasificar({"jsonrpc": "2.0", "method": "notifications/initialized"}) == Notificacion(
        "notifications/initialized"
    )
    assert clasificar({"jsonrpc": "2.0", "id": 3, "result": {}}) == RespuestaDelCliente()
    assert clasificar(mensaje("ping", id_peticion="abc")) == Peticion("abc", "ping", {})


@pytest.mark.parametrize(
    "datos",
    [
        [mensaje("ping")],
        {"jsonrpc": "1.0", "id": 1, "method": "ping"},
        {"id": 1, "method": "ping"},
        "texto",
        mensaje("ping", id_peticion=True),
        mensaje("ping", id_peticion=None),
        mensaje("ping", id_peticion=2**60),
        mensaje("ping", id_peticion="x" * 129),
        mensaje("m" * 129),
        {"jsonrpc": "2.0", "id": 1},
    ],
    ids=[
        "lote",
        "otra-version",
        "sin-jsonrpc",
        "no-objeto",
        "id-bool",
        "id-null",
        "id-enorme",
        "id-largo",
        "method-largo",
        "sin-method",
    ],
)
def test_spec0007_rf02_rechaza_formas_invalidas(datos: Any) -> None:
    with pytest.raises(ErrorProtocolo) as error:
        clasificar(datos)
    assert error.value.codigo == PETICION_INVALIDA


def test_spec0007_rf02_json_invalido_o_anidado() -> None:
    for cuerpo in (b"{no es json", b"[" * 200_000 + b"]" * 200_000):
        with pytest.raises(ErrorProtocolo) as error:
            leer(cuerpo)
        assert error.value.codigo == ERROR_DE_LECTURA


def test_spec0007_e3_negociacion() -> None:
    assert negociar("2025-06-18") == "2025-06-18"
    assert negociar("2025-11-25") == "2025-11-25"
    assert negociar("2024-11-05") == "2025-11-25"
    assert negociar(None) == "2025-11-25"


# --- H1: conexión


def test_spec0007_e3_initialize(cliente: TestClient) -> None:
    respuesta = cliente.post(MCP, json=iniciar(), headers=SOPORTE)
    assert respuesta.status_code == 200
    assert len(respuesta.headers[SESION_MCP]) >= 32
    resultado = respuesta.json()["result"]
    assert resultado["protocolVersion"] == "2025-11-25"
    assert resultado["capabilities"] == {"tools": {}}
    assert resultado["serverInfo"]["name"] == "AgentGuard"
    assert respuesta.json()["id"] == 1

    vieja = iniciar({"protocolVersion": "2025-06-18", "capabilities": {}})
    respuesta = cliente.post(MCP, json=vieja, headers=SOPORTE)
    assert respuesta.json()["result"]["protocolVersion"] == "2025-06-18"


@pytest.mark.parametrize(
    "token", [None, "token-inventado-0123456789", TOKEN_ADMIN], ids=["sin", "invalido", "admin"]
)
def test_spec0007_e2_sin_token_de_agente_401(cliente: TestClient, token: str | None) -> None:
    cabeceras = {"Accept": ACEPTA}
    if token is not None:
        cabeceras["Authorization"] = f"Bearer {token}"
    # Un cuerpo inválido no cambia nada: sin token no se lee el mensaje.
    for cuerpo in (iniciar(), {"basura": MARCA}):
        respuesta = cliente.post(MCP, json=cuerpo, headers=cabeceras)
        assert respuesta.status_code == 401
        assert respuesta.headers["WWW-Authenticate"] == "Bearer"
        assert "jsonrpc" not in respuesta.text


def test_spec0007_e6_origin(cliente: TestClient) -> None:
    ajeno = cliente.post(MCP, json=iniciar(), headers={**SOPORTE, "Origin": "https://malo.ejemplo"})
    assert ajeno.status_code == 403
    sin_token = cliente.post(MCP, json=iniciar(), headers={"Origin": "https://malo.ejemplo"})
    assert sin_token.status_code == 403  # antes de autenticar
    permitido = {**SOPORTE, "Origin": "https://panel.ejemplo"}
    assert cliente.post(MCP, json=iniciar(), headers=permitido).status_code == 200


def test_spec0007_e6_sin_origenes_configurados_rechaza_todo_origin(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path, api: ApiFalsa
) -> None:
    with armar(settings_prueba, postgres, tmp_path, api, almacen=AlmacenMemoria()) as cliente:
        con = {**SOPORTE, "Origin": "http://localhost:5173"}
        assert cliente.post(MCP, json=iniciar(), headers=con).status_code == 403
        assert cliente.post(MCP, json=iniciar(), headers=SOPORTE).status_code == 200


def test_spec0007_e1_accept(cliente: TestClient) -> None:
    html = {**SOPORTE, "Accept": "text/html"}
    assert cliente.post(MCP, json=iniciar(), headers=html).status_code == 406
    for accept in ("application/json", "*/*", ACEPTA):
        cabeceras = {**SOPORTE, "Accept": accept}
        assert cliente.post(MCP, json=iniciar(), headers=cabeceras).status_code == 200


@pytest.mark.parametrize(
    ("cuerpo", "codigo"),
    [
        (b"{no es json " + MARCA.encode(), ERROR_DE_LECTURA),
        (b'[{"jsonrpc": "2.0", "id": 1, "method": "ping"}]', PETICION_INVALIDA),
        (b'{"jsonrpc": "1.0", "id": 1, "method": "' + MARCA.encode() + b'"}', PETICION_INVALIDA),
    ],
    ids=["no-json", "lote", "otra-version"],
)
def test_spec0007_e1_mensaje_invalido_400_sin_eco(
    cliente: TestClient, cuerpo: bytes, codigo: int
) -> None:
    respuesta = cliente.post(
        MCP, content=cuerpo, headers={**SOPORTE, "Content-Type": "application/json"}
    )
    assert respuesta.status_code == 400
    assert respuesta.json()["error"]["code"] == codigo
    assert respuesta.json()["id"] is None
    assert MARCA not in respuesta.text


def test_spec0007_e4_sesion_y_version(cliente: TestClient) -> None:
    mcp = ClienteMcp(cliente)
    sin_sesion = cliente.post(MCP, json=mensaje("ping"), headers=SOPORTE)
    assert sin_sesion.status_code == 400
    inventada = {**SOPORTE, SESION_MCP: "x" * 32}
    assert cliente.post(MCP, json=mensaje("ping"), headers=inventada).status_code == 404

    otra_version = {**mcp.cabeceras(), VERSION_MCP: "2024-11-05"}
    assert cliente.post(MCP, json=mensaje("ping"), headers=otra_version).status_code == 400
    sin_version = {k: v for k, v in mcp.cabeceras().items() if k != VERSION_MCP}
    assert cliente.post(MCP, json=mensaje("ping"), headers=sin_version).status_code == 200


def test_spec0007_e4_sesion_de_otro_agente_404(cliente: TestClient) -> None:
    lector = ClienteMcp(cliente, TOKEN_LECTOR)
    ajena = {**SOPORTE, SESION_MCP: lector.sesion, VERSION_MCP: lector.version}
    assert cliente.post(MCP, json=mensaje("tools/list"), headers=ajena).status_code == 404
    assert cliente.delete(MCP, headers=ajena).status_code == 404
    assert lector.pedir("ping") == {}  # sigue siendo del lector


def test_spec0007_e4_sesion_rest_no_sirve_como_mcp(cliente: TestClient) -> None:
    """Una sesión de contención abierta por REST no es una sesión MCP (D-02)."""
    rest = cliente.post("/api/v1/inyeccion/sesiones", headers=SOPORTE).json()["sesion"]
    cabeceras = {**SOPORTE, SESION_MCP: rest}
    assert cliente.post(MCP, json=mensaje("ping"), headers=cabeceras).status_code == 404


def test_spec0007_e5_metodos(cliente: TestClient) -> None:
    mcp = ClienteMcp(cliente)
    assert mcp.pedir("ping") == {}
    desconocido = mcp.enviar("resources/list").json()
    assert desconocido["error"]["code"] == -32601
    otra_vez = mcp.enviar("initialize", iniciar()["params"])
    assert otra_vez.headers[SESION_MCP] != mcp.sesion  # reconectar abre otra sesión
    assert mcp.pedir("ping") == {}  # la anterior sigue viva hasta que venza o se cierre
    params_lista = cliente.post(
        MCP,
        json={"jsonrpc": "2.0", "id": 9, "method": "tools/list", "params": [MARCA]},
        headers=mcp.cabeceras(),
    )
    assert params_lista.json()["error"]["code"] == -32602
    assert MARCA not in params_lista.text


def test_spec0007_e5_notificaciones_y_respuestas_202(cliente: TestClient) -> None:
    mcp = ClienteMcp(cliente)
    for cuerpo in (
        {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}},
        {"jsonrpc": "2.0", "id": 7, "result": {}},
    ):
        respuesta = cliente.post(MCP, json=cuerpo, headers=mcp.cabeceras())
        assert respuesta.status_code == 202
        assert respuesta.content == b""


def test_spec0007_e1_get_405(cliente: TestClient) -> None:
    respuesta = cliente.get(MCP, headers=SOPORTE)
    assert respuesta.status_code == 405
    assert respuesta.headers["Allow"] == "POST, DELETE"


def test_spec0007_e17_delete_cierra(cliente: TestClient) -> None:
    mcp = ClienteMcp(cliente)
    assert mcp.cerrar().status_code == 204
    assert mcp.enviar("ping").status_code == 404
    assert mcp.cerrar().status_code == 404
    sin_sesion = cliente.delete(MCP, headers=SOPORTE)
    assert sin_sesion.status_code == 400


def test_spec0007_rf03_sin_broker_503(
    settings_prueba: Settings, postgres: DobleDependencia
) -> None:
    app = crear_app(
        settings_prueba,
        [postgres],
        entorno=entorno(),
        resolutor=ResolutorFalso(),
        identidad=identidad_de_prueba(),
    )
    with TestClient(app) as cliente:
        assert cliente.post(MCP, json=iniciar(), headers=SOPORTE).status_code == 503


def test_spec0007_e18_estado(cliente: TestClient) -> None:
    assert cliente.get(ESTADO_MCP, headers=SOPORTE).status_code == 401
    mcp = ClienteMcp(cliente)
    ClienteMcp(cliente, TOKEN_LECTOR)
    mcp.llamar("eco__query", {"q": "pedido"})
    estado = cliente.get(ESTADO_MCP, headers=APROBADOR)
    assert estado.status_code == 200
    contenido = estado.json()
    assert contenido["activo"] is True
    assert contenido["versiones"] == ["2025-11-25", "2025-06-18"]
    assert contenido["sesiones"] == {"soporte": 1, "lector": 1}
    assert contenido["llamadas"] == {"ok": 1}
    assert contenido["origenes"] == 1
    assert mcp.sesion not in estado.text
    mcp.cerrar()
    assert cliente.get(ESTADO_MCP, headers=APROBADOR).json()["sesiones"] == {"lector": 1}
