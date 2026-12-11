"""SPEC-0017 D-01 y D-02: sin la base de sesiones, nada de lo que pasa por la contención se ejecuta.

Antes una base caída no afectaba a la contención (vivía en memoria); ahora no hay forma de saber si
la sesión está contaminada, así que se niega (`503`, reintentable) en vez de ejecutar a ciegas.
Si la base falla *después* de enviar, el contenido no se entrega (`424`: ya se ejecutó).
"""

from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from tests.dobles.aprobaciones import AlmacenMemoria
from tests.dobles.dependencias import DobleDependencia
from tests.dobles.sesiones import AlmacenSesionesMemoria
from tests.mcp_util import MCP, ClienteMcp, cuerpo, iniciar, metadatos
from tests.secretos_util import ApiFalsa
from tests.test_spec0006_api import (
    ECO,
    ISSUE,
    PARAMETROS_ISSUE,
    SESION,
    SESIONES,
    SIGILOSA,
    SOPORTE,
    WEB,
    abrir,
    armar,
)

# SPEC-0010 RF-05: en modo integrado y con el broker aparte.
pytestmark = pytest.mark.usefixtures("modo_broker")

INSPECCION = "/api/v1/inyeccion/inspeccion"
ESTADO_INYECCION = "/api/v1/inyeccion/estado"
CONSULTA = {"parametros": {"q": "pedido 17"}}
ARGUMENTOS_ISSUE = PARAMETROS_ISSUE["parametros"]
MENSAJE_503 = "Servicio no disponible temporalmente"


@pytest.fixture
def api() -> ApiFalsa:
    return ApiFalsa()


@pytest.fixture
def sesiones() -> AlmacenSesionesMemoria:
    return AlmacenSesionesMemoria()


@pytest.fixture
def cliente(
    settings_prueba: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    api: ApiFalsa,
    sesiones: AlmacenSesionesMemoria,
) -> Iterator[TestClient]:
    with armar(
        settings_prueba, postgres, tmp_path, api, almacen=AlmacenMemoria(), sesiones=sesiones
    ) as cliente:
        yield cliente


# --- D-01 / E6: base caída → 503 y nada sale


def test_spec0017_e6_base_caida_las_acciones_del_broker_dan_503_y_nada_sale(
    cliente: TestClient, api: ApiFalsa, sesiones: AlmacenSesionesMemoria
) -> None:
    sesion = abrir(cliente)
    sesiones.caida = True
    for ruta, cabeceras in (
        (ISSUE, SOPORTE),  # con efecto, sesión implícita
        (ECO, SOPORTE),  # lectura: tampoco: no se sabría si la sesión está contaminada
        (ISSUE, sesion),  # con efecto, sesión explícita
        (ECO, sesion),
    ):
        respuesta = cliente.post(ruta, json=PARAMETROS_ISSUE | CONSULTA, headers=cabeceras)
        assert respuesta.status_code == 503, (ruta, respuesta.text)
        assert respuesta.json() == {"detail": MENSAJE_503}
    assert api.recibidas == []  # ni un solo envío


def test_spec0017_e6_base_caida_el_egreso_web_da_503_y_nada_sale(
    cliente: TestClient, api: ApiFalsa, sesiones: AlmacenSesionesMemoria
) -> None:
    sesiones.caida = True
    lectura = cliente.post(WEB, json={"url": "https://eco.ejemplo/pagina"}, headers=SOPORTE)
    envio = {"metodo": "POST", "url": "https://eco.ejemplo/f", "cuerpo": {"a": 1}}
    escritura = cliente.post(WEB, json=envio, headers=SOPORTE)
    assert (lectura.status_code, escritura.status_code) == (503, 503)
    assert api.recibidas == []


def test_spec0017_e6_base_caida_inspeccion_y_sesiones_dan_503(
    cliente: TestClient, sesiones: AlmacenSesionesMemoria
) -> None:
    sesion = abrir(cliente)
    sesiones.caida = True
    inspeccion = {"contenido": "nota", "origen": "memoria"}
    assert cliente.post(INSPECCION, json=inspeccion, headers=SOPORTE).status_code == 503
    assert cliente.post(INSPECCION, json=inspeccion, headers=sesion).status_code == 503
    assert cliente.post(SESIONES, headers=SOPORTE).status_code == 503
    assert cliente.delete(f"{SESIONES}/{sesion[SESION]}", headers=SOPORTE).status_code == 503


def test_spec0017_e6_base_caida_mcp_da_503_y_nada_sale(
    cliente: TestClient, api: ApiFalsa, sesiones: AlmacenSesionesMemoria
) -> None:
    mcp = ClienteMcp(cliente)
    sesiones.caida = True
    abrir_otra = cliente.post(MCP, json=iniciar(), headers=mcp.cabeceras(sesion=False))
    assert abrir_otra.status_code == 503  # ni siquiera se abre una sesión nueva
    for metodo, params in (
        ("tools/list", None),
        ("tools/call", {"name": "eco__query", "arguments": {"q": "x"}}),
        (
            "tools/call",
            {"name": "github__crear_issue", "arguments": PARAMETROS_ISSUE["parametros"]},
        ),
    ):
        assert mcp.enviar(metodo, params).status_code == 503, metodo
    assert api.recibidas == []


def test_spec0017_e8_health_sigue_en_200_con_la_base_de_sesiones_caida(
    cliente: TestClient, sesiones: AlmacenSesionesMemoria
) -> None:
    sesiones.caida = True
    assert cliente.get("/api/v1/health").status_code == 200


def test_spec0017_e6_el_503_es_reintentable_vuelve_la_base_y_sigue_igual(
    cliente: TestClient, api: ApiFalsa, sesiones: AlmacenSesionesMemoria
) -> None:
    sesion = abrir(cliente)
    sesiones.caida = True
    assert cliente.post(ECO, json=CONSULTA, headers=sesion).status_code == 503
    sesiones.caida = False
    assert cliente.post(ECO, json=CONSULTA, headers=sesion).status_code == 200


# --- D-02 / E7: la base falla después de enviar


def _contenido_no_confiable(api: ApiFalsa) -> None:
    api.manejador = lambda _: httpx.Response(200, text=SIGILOSA)


def test_spec0017_e7_si_no_se_guarda_la_marca_no_se_entrega_el_contenido_broker(
    cliente: TestClient, api: ApiFalsa, sesiones: AlmacenSesionesMemoria
) -> None:
    sesion = abrir(cliente)
    _contenido_no_confiable(api)
    sesiones.fallar_en = {"contaminar"}  # la lectura se hace, pero la marca no se guarda
    respuesta = cliente.post(ECO, json=CONSULTA, headers=sesion)
    assert respuesta.status_code == 424
    assert SIGILOSA not in respuesta.text
    assert "no se entregó" in respuesta.json()["detail"].lower()
    assert len(api.recibidas) == 1  # la acción sí salió: por eso no es reintentable


def test_spec0017_e7_si_no_se_guarda_la_marca_no_se_entrega_el_contenido_web(
    cliente: TestClient, api: ApiFalsa, sesiones: AlmacenSesionesMemoria
) -> None:
    sesion = abrir(cliente)
    _contenido_no_confiable(api)
    sesiones.fallar_en = {"contaminar"}
    respuesta = cliente.post(WEB, json={"url": "https://eco.ejemplo/pagina"}, headers=sesion)
    assert respuesta.status_code == 424
    assert SIGILOSA not in respuesta.text
    assert len(api.recibidas) == 1


def test_spec0017_e7_si_ya_estaba_contaminada_y_no_hay_nada_que_guardar_se_entrega(
    cliente: TestClient, api: ApiFalsa, sesiones: AlmacenSesionesMemoria
) -> None:
    sesion = abrir(cliente)
    _contenido_no_confiable(api)
    assert cliente.post(ECO, json=CONSULTA, headers=sesion).status_code == 200  # ya contaminada
    sesiones.fallar_en = {"contaminar", "anotar"}
    respuesta = cliente.post(ECO, json=CONSULTA, headers=sesion)
    assert respuesta.status_code == 200 and SIGILOSA in respuesta.text


def test_spec0017_e7_la_inspeccion_sin_envio_da_503(
    cliente: TestClient, sesiones: AlmacenSesionesMemoria
) -> None:
    sesion = abrir(cliente)
    sesiones.fallar_en = {"contaminar"}
    respuesta = cliente.post(
        INSPECCION, json={"contenido": SIGILOSA, "origen": "web"}, headers=sesion
    )
    assert respuesta.status_code == 503
    assert SIGILOSA not in respuesta.text


def test_spec0017_e7_mcp_error_de_herramienta_sin_el_contenido(
    cliente: TestClient, api: ApiFalsa, sesiones: AlmacenSesionesMemoria
) -> None:
    mcp = ClienteMcp(cliente)
    _contenido_no_confiable(api)
    sesiones.fallar_en = {"contaminar"}
    resultado = mcp.llamar("eco__query", {"q": "pedido 17"})
    assert resultado["isError"] is True
    assert SIGILOSA not in str(resultado)
    assert metadatos(resultado) == {"estado": 424}
    assert "no se entregó" in cuerpo(resultado).lower()
    assert len(api.recibidas) == 1
