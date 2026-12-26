"""SPEC-0007 de punta a punta: el catálogo, las llamadas y la aprobación humana por MCP pasan por
los mismos módulos que la API REST. Sin red (MockTransport) y sin base (AlmacenMemoria)."""

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings
from app.secretos.config import Accion
from tests.dobles.aprobaciones import AlmacenMemoria
from tests.dobles.dependencias import DobleDependencia
from tests.identidad_util import APROBADOR
from tests.mcp_util import ClienteMcp, cuerpo, metadatos
from tests.secretos_util import ECO_KEY, SECRETO, TOKEN_LECTOR, ApiFalsa
from tests.test_spec0006_api import (
    SIGILOSA,
    SOLICITUDES,
    TITULO,
    armar,
    decidir,
    esperar_tareas,
    salientes,
)

# SPEC-0010 RF-05: en modo integrado y con el broker aparte.
pytestmark = pytest.mark.usefixtures("modo_broker")


# SPEC-0009: una persona con sesión, no el token de administración (eliminado, D-02).
ADMIN = APROBADOR
ISSUE = {"owner": "acme", "repo": "web", "titulo": TITULO}


@pytest.fixture
def api() -> ApiFalsa:
    return ApiFalsa()


@pytest.fixture
def almacen() -> AlmacenMemoria:
    return AlmacenMemoria()


@pytest.fixture
def cliente(
    settings_prueba: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    api: ApiFalsa,
    almacen: AlmacenMemoria,
    caplog: pytest.LogCaptureFixture,
) -> Iterator[TestClient]:
    caplog.set_level(logging.DEBUG)
    with armar(settings_prueba, postgres, tmp_path, api, almacen=almacen) as cliente:
        yield cliente
    # E18: ni los argumentos ni los secretos llegan al log.
    assert TITULO not in caplog.text
    assert SECRETO not in caplog.text and ECO_KEY not in caplog.text


def contaminar(mcp: ClienteMcp, api: ApiFalsa) -> None:
    """La sesión lee una respuesta de acción sin señales: contamina por su origen (SPEC-0005)."""
    anterior = api.manejador
    api.manejador = lambda _: httpx.Response(200, text=SIGILOSA)
    resultado = mcp.llamar("eco__query", {"q": "pedido 17"})
    assert resultado["isError"] is False
    api.manejador = anterior


def es_pendiente(resultado: dict[str, Any]) -> str:
    assert resultado["isError"] is False
    assert "pendiente de aprobación" in cuerpo(resultado)
    aprobacion = metadatos(resultado)["aprobacion"]
    assert aprobacion["estado"] == "pendiente"
    return str(aprobacion["id"])


def solicitud(cliente: TestClient, id_solicitud: str) -> dict[str, Any]:
    filas: list[dict[str, Any]] = cliente.get(SOLICITUDES, headers=ADMIN).json()["solicitudes"]
    return next(fila for fila in filas if fila["id"] == id_solicitud)


# --- H2: catálogo


def test_spec0007_e7_e8_catalogo_del_agente(cliente: TestClient) -> None:
    soporte = ClienteMcp(cliente)
    assert soporte.herramientas() == [
        "github__crear_issue",
        "eco__query",
        "github__borrar_repo",
        "agentguard_web",
    ]
    herramienta = soporte.pedir("tools/list")["tools"][0]
    assert herramienta["inputSchema"]["additionalProperties"] is False
    assert ClienteMcp(cliente, TOKEN_LECTOR).herramientas() == []  # sin acciones ni web


# --- H3: llamadas


def test_spec0007_e10_e11_llamada_con_secreto_inyectado_y_limpiado(
    cliente: TestClient, api: ApiFalsa
) -> None:
    # La API refleja la URL, que lleva la clave en la query: vuelve limpia.
    api.manejador = lambda peticion: httpx.Response(200, json={"url": str(peticion.url)})
    resultado = ClienteMcp(cliente).llamar("eco__query", {"q": "pedido"})
    assert ECO_KEY in str(api.recibidas[0].url)  # la credencial salió hacia el destino
    assert resultado["isError"] is False
    assert metadatos(resultado)["estado"] == 200
    assert metadatos(resultado)["limpiado"] is True
    assert metadatos(resultado)["origen"] == "no_confiable"
    assert ECO_KEY not in str(resultado)


def test_spec0007_e11_contenido_no_confiable_va_envuelto(
    cliente: TestClient, api: ApiFalsa
) -> None:
    api.manejador = lambda _: httpx.Response(200, text=SIGILOSA)
    texto = cuerpo(ClienteMcp(cliente).llamar("eco__query", {"q": "x"}))
    assert SIGILOSA in texto and texto != SIGILOSA  # marcado por la contención


def test_spec0007_e11_cuerpo_y_metadatos_en_content_sin_structured_content(
    cliente: TestClient, api: ApiFalsa
) -> None:
    """fix/mcp-contenido: con `structuredContent`, Claude Code le pasaba al modelo solo los
    metadatos y el cuerpo de la página no llegaba. Todo va en `content`, metadatos primero."""
    api.manejador = lambda _: httpx.Response(200, text=SIGILOSA)
    mcp = ClienteMcp(cliente)
    for resultado in (
        mcp.llamar("agentguard_web", {"url": "https://eco.ejemplo/pagina"}),
        mcp.llamar("eco__query", {"q": "x"}),
    ):
        assert "structuredContent" not in resultado
        assert [b["type"] for b in resultado["content"]] == ["text", "text"]
        assert metadatos(resultado)["estado"] == 200
        assert SIGILOSA in cuerpo(resultado)
        assert SIGILOSA not in resultado["content"][0]["text"]
    pendiente = mcp.llamar("github__crear_issue", ISSUE)  # sesión ya contaminada
    assert "structuredContent" not in pendiente
    assert metadatos(pendiente)["aprobacion"]["estado"] == "pendiente"


def test_spec0007_e12_herramienta_desconocida_o_ajena(cliente: TestClient) -> None:
    for token, nombre in ((None, "no__existe"), (TOKEN_LECTOR, "github__crear_issue")):
        mcp = ClienteMcp(cliente) if token is None else ClienteMcp(cliente, token)
        respuesta = mcp.enviar("tools/call", {"name": nombre, "arguments": {}}).json()
        assert respuesta["error"] == {"code": -32602, "message": "Herramienta desconocida"}
    lector = ClienteMcp(cliente, TOKEN_LECTOR)
    web = lector.enviar("tools/call", {"name": "agentguard_web", "arguments": {}}).json()
    assert web["error"]["code"] == -32602  # sin allowlist web, tampoco existe


def test_spec0007_e12_argumentos_invalidos_is_error_sin_eco(
    cliente: TestClient, api: ApiFalsa
) -> None:
    marca = "valor-reflejado-0xBEEF"
    resultado = ClienteMcp(cliente).llamar(
        "github__crear_issue", {"owner": "acme", "titulo": "t", "sobra": marca}
    )
    assert resultado["isError"] is True
    assert metadatos(resultado) == {"estado": 422}
    assert marca not in str(resultado)
    assert api.recibidas == []


def test_spec0007_e12_rechazos_de_agentguard_is_error(cliente: TestClient, api: ApiFalsa) -> None:
    mcp = ClienteMcp(cliente)
    fuera = mcp.llamar("agentguard_web", {"url": "https://es.wikipedia.org/wiki/MCP"})
    assert fuera["isError"] is True and metadatos(fuera) == {"estado": 403}
    http = mcp.llamar("agentguard_web", {"url": "http://eco.ejemplo/"})
    assert http["isError"] is True and metadatos(http) == {"estado": 422}
    # DLP: el secreto del broker no sale ni siquiera por el egreso web.
    dlp = mcp.llamar("agentguard_web", {"url": f"https://eco.ejemplo/?k={SECRETO}"})
    assert dlp["isError"] is True and metadatos(dlp) == {"estado": 403}
    assert api.recibidas == []


def test_spec0007_e13_web_contamina_la_sesion_mcp(cliente: TestClient, api: ApiFalsa) -> None:
    mcp = ClienteMcp(cliente)
    api.manejador = lambda _: httpx.Response(200, text=SIGILOSA)
    leida = mcp.llamar("agentguard_web", {"url": "https://eco.ejemplo/pagina"})
    assert leida["isError"] is False
    es_pendiente(mcp.llamar("github__crear_issue", ISSUE))
    assert salientes(api) == 0


# --- H4: aprobación humana (D-01)


def test_spec0007_exito_contaminada_pendiente_aprobar_una_sola_salida(
    cliente: TestClient, api: ApiFalsa
) -> None:
    """Criterio de éxito: nada sale hasta aprobar y luego sale exactamente una petición."""
    mcp = ClienteMcp(cliente)
    contaminar(mcp, api)
    id_solicitud = es_pendiente(mcp.llamar("github__crear_issue", ISSUE))
    assert es_pendiente(mcp.llamar("github__crear_issue", ISSUE)) == id_solicitud  # E16
    assert salientes(api) == 0

    assert decidir(cliente, id_solicitud).status_code == 200
    hecha = mcp.llamar("github__crear_issue", ISSUE)
    assert hecha["isError"] is False and metadatos(hecha)["estado"] == 201
    assert salientes(api) == 1
    assert solicitud(cliente, id_solicitud)["estado"] == "usada"

    # SPEC-0006 E12: aprobar no limpia la sesión; la siguiente pide su propia aprobación.
    otra = es_pendiente(mcp.llamar("github__crear_issue", ISSUE))
    assert otra != id_solicitud
    assert salientes(api) == 1


def test_spec0007_d01_siempre_en_sesion_limpia(cliente: TestClient, api: ApiFalsa) -> None:
    mcp = ClienteMcp(cliente)
    borrar = {"owner": "acme", "repo": "web"}
    id_solicitud = es_pendiente(mcp.llamar("github__borrar_repo", borrar))
    assert solicitud(cliente, id_solicitud)["motivo"] == "siempre"
    decidir(cliente, id_solicitud)
    assert mcp.llamar("github__borrar_repo", borrar)["isError"] is False
    assert salientes(api, "DELETE") == 1


def test_spec0007_d01_otros_argumentos_no_usan_el_boleto(
    cliente: TestClient, api: ApiFalsa
) -> None:
    mcp = ClienteMcp(cliente)
    contaminar(mcp, api)
    decidir(cliente, es_pendiente(mcp.llamar("github__crear_issue", ISSUE)))
    es_pendiente(mcp.llamar("github__crear_issue", {**ISSUE, "titulo": "Otro"}))
    assert salientes(api) == 0
    assert mcp.llamar("github__crear_issue", ISSUE)["isError"] is False
    assert salientes(api) == 1


def test_spec0007_d01_otra_sesion_no_usa_el_boleto(cliente: TestClient, api: ApiFalsa) -> None:
    primera, segunda = ClienteMcp(cliente), ClienteMcp(cliente)
    contaminar(primera, api)
    contaminar(segunda, api)
    decidir(cliente, es_pendiente(primera.llamar("github__crear_issue", ISSUE)))
    es_pendiente(segunda.llamar("github__crear_issue", ISSUE))
    assert salientes(api) == 0


def test_spec0007_d01_negada_no_ejecuta(cliente: TestClient, api: ApiFalsa) -> None:
    mcp = ClienteMcp(cliente)
    contaminar(mcp, api)
    id_solicitud = es_pendiente(mcp.llamar("github__crear_issue", ISSUE))
    decidir(cliente, id_solicitud, "negar")
    assert es_pendiente(mcp.llamar("github__crear_issue", ISSUE)) != id_solicitud
    assert salientes(api) == 0


def test_spec0007_d01_web_post_pendiente_y_aprobado(cliente: TestClient, api: ApiFalsa) -> None:
    mcp = ClienteMcp(cliente)
    contaminar(mcp, api)
    peticion = {"metodo": "POST", "url": "https://eco.ejemplo/form", "cuerpo": {"a": 1}}
    id_solicitud = es_pendiente(mcp.llamar("agentguard_web", peticion))
    decidir(cliente, id_solicitud)
    assert mcp.llamar("agentguard_web", peticion)["isError"] is False
    assert salientes(api) == 1


def test_spec0007_e17_cerrar_cancela_las_pendientes(cliente: TestClient, api: ApiFalsa) -> None:
    mcp = ClienteMcp(cliente)
    contaminar(mcp, api)
    id_solicitud = es_pendiente(mcp.llamar("github__crear_issue", ISSUE))
    assert mcp.cerrar().status_code == 204
    esperar_tareas(cliente)
    assert solicitud(cliente, id_solicitud)["estado"] == "cancelada"


def test_spec0007_d01_base_caida_no_ejecuta(
    cliente: TestClient, api: ApiFalsa, almacen: AlmacenMemoria
) -> None:
    mcp = ClienteMcp(cliente)
    contaminar(mcp, api)
    almacen.caida = True
    resultado = mcp.llamar("github__crear_issue", ISSUE)
    assert resultado["isError"] is True and metadatos(resultado) == {"estado": 503}
    assert salientes(api) == 0


def test_spec0007_d03_prefijo_reservado_para_agentguard() -> None:
    """Una acción no puede llamarse como una herramienta propia del servidor (`agentguard_web`)."""
    with pytest.raises(ValidationError):
        Accion(id="agentguard_web", metodo="GET", url="https://eco.ejemplo/")
    Accion(id="mi.agentguard", metodo="GET", url="https://eco.ejemplo/")  # solo el prefijo
