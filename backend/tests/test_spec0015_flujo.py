"""SPEC-0015 de punta a punta (H2; E1, E6 a E8, E11, P-02, P-06, P-07, RF-07): pendiente →
anuncio → firma en la página del broker → aprobar en el dashboard → ejecutar.

Corre en los dos modos donde aplica (SPEC-0010 RF-05). En modo aparte el broker tiene
`APROBADORES_CONFIG` con los orígenes de su página; la prueba firma ahí como lo haría la persona
(`tests/firma_util.Autenticador`, sin navegador). En modo integrado no hay otro proceso que
muestre la página: no se anuncia ni se pide firma (SPEC-0014 E11).
"""

import asyncio
import json
import logging
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.aprobacion.puerta import OTRO_FIRMANTE, SIN_ANUNCIO, SIN_BROKER, SIN_FIRMA
from app.core.config import Settings
from app.secretos.config import Accion
from app.secretos.ejecutor import BrokerNoDisponible
from tests.broker_util import TOKEN_SERVICIO, URL_CANAL, URL_PAGINA
from tests.dobles.aprobaciones import AlmacenMemoria
from tests.dobles.dependencias import DobleDependencia
from tests.firma_util import ORIGEN, ORIGEN_PAGINA, Autenticador, escribir_configuracion
from tests.identidad_util import APROBADOR
from tests.mcp_util import ClienteMcp, metadatos
from tests.secretos_util import ApiFalsa
from tests.test_spec0014_flujo import (
    PARAMETROS,
    SOLICITUDES,
    abrir,
    aprobador_en_el_log,
    armar,
    borrados,
    decidir,
    fila,
    pedir_borrar,
    pendiente,
)

pytestmark = pytest.mark.usefixtures("modo_broker")

PAGINA = "/pagina/v1/solicitudes"
OTROS = {"owner": "acme", "repo": "produccion"}  # lo que anuncia un principal comprometido


@pytest.fixture(scope="module")
def ana() -> Autenticador:
    """La passkey de `ana`, la aprobadora de `identidad_de_prueba()`."""
    return Autenticador(-7, usuario="ana")


@pytest.fixture(scope="module")
def bea() -> Autenticador:
    """Otra aprobadora del archivo del broker, sin cuenta en el dashboard."""
    return Autenticador(-8, usuario="bea")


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
    ana: Autenticador,
    bea: Autenticador,
    caplog: pytest.LogCaptureFixture,
) -> Iterator[TestClient]:
    caplog.set_level(logging.DEBUG)
    aprobadores = escribir_configuracion(tmp_path, ana, bea, origenes=(ORIGEN_PAGINA,))
    with armar(settings_prueba, postgres, tmp_path, api, almacen, aprobadores) as cliente:
        yield cliente


def solo_aparte(modo_broker: str) -> None:
    if modo_broker != "aparte":
        pytest.skip("en modo integrado no hay página del broker (SPEC-0014 E11)")


def pagina(cliente: TestClient) -> TestClient:
    """La página del broker, en su propio puerto (P-01), como la abre el navegador."""
    broker = cliente.app.state.broker_aparte  # type: ignore[attr-defined]
    return TestClient(broker, base_url=URL_PAGINA)


def canal(cliente: TestClient) -> TestClient:
    """El canal del broker con su token: lo que usa el proceso principal."""
    return TestClient(
        cliente.app.state.broker_aparte,  # type: ignore[attr-defined]
        base_url=URL_CANAL,
        headers={"Authorization": f"Bearer {TOKEN_SERVICIO}"},
    )


def vista(cliente: TestClient, id_solicitud: str) -> httpx.Response:
    respuesta: httpx.Response = pagina(cliente).get(f"{PAGINA}/{id_solicitud}")
    return respuesta


def firmar_en_la_pagina(
    cliente: TestClient, id_solicitud: str, autenticador: Autenticador, origen: str = ORIGEN_PAGINA
) -> httpx.Response:
    """Lo que hace la persona: abre el enlace, lee y firma con su passkey. `origen`: el que
    escribe el navegador en `clientDataJSON` (el del dashboard, si la firma se hizo allá)."""
    leida = vista(cliente, id_solicitud)
    assert leida.status_code == 200, leida.text
    asercion = autenticador.firmar_en(leida.json()["desafio"], origen=origen)
    respuesta: httpx.Response = pagina(cliente).post(
        f"{PAGINA}/{id_solicitud}/firma",
        json=asercion.model_dump(),
        headers={"Origin": ORIGEN_PAGINA},
    )
    return respuesta


def auditoria(caplog: pytest.LogCaptureFixture, nombre: str) -> list[dict[str, Any]]:
    return [
        json.loads(r.getMessage())
        for r in caplog.records
        if r.name == nombre and r.getMessage().startswith("{")
    ]


# --- H2: el recorrido completo (E1, E6, E8)


def test_spec0015_flujo_rest(
    cliente: TestClient,
    api: ApiFalsa,
    ana: Autenticador,
    modo_broker: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    aparte = modo_broker == "aparte"
    assert fila(cliente, id_solicitud)["requiere_firma"] is aparte
    if aparte:
        # E1, E3: la página muestra lo que el broker validó (el anuncio), no lo del dashboard.
        mostrado = vista(cliente, id_solicitud).json()
        assert mostrado["agente"] == "soporte" and mostrado["accion"] == "github.borrar_repo"
        assert mostrado["parametros"] == PARAMETROS and mostrado["firmante"] is None
        assert mostrado["metodo"] == "DELETE" and mostrado["host"] == "api.github.com"
        firmada = firmar_en_la_pagina(cliente, id_solicitud, ana)
        assert firmada.status_code == 200 and firmada.json() == {"usuario": "ana"}
    decidida = decidir(cliente, id_solicitud)
    assert decidida.status_code == 200, decidida.text
    assert decidida.json()["decidida_por"] == "ana"
    respuesta = pedir_borrar(cliente, sesion, id_solicitud)
    assert respuesta.status_code == 200, respuesta.text
    assert borrados(api) == 1
    # El broker aparte registra quién firmó; en integrado no hay broker que verifique.
    assert aprobador_en_el_log(caplog) == ("ana" if aparte else None)
    # El boleto y el anuncio ya se usaron: ni el principal ni el broker los aceptan otra vez.
    assert pedir_borrar(cliente, sesion, id_solicitud).status_code == 403
    assert borrados(api) == 1
    if aparte:
        assert vista(cliente, id_solicitud).status_code == 404


def test_spec0015_flujo_mcp_por_huella(
    cliente: TestClient, api: ApiFalsa, ana: Autenticador, modo_broker: str
) -> None:
    """La sesión MCP consume por huella (SPEC-0007 D-01): el id viaja igual al broker (P-06)."""
    mcp = ClienteMcp(cliente)
    resultado = mcp.llamar("github__borrar_repo", PARAMETROS)
    id_solicitud = str(metadatos(resultado)["aprobacion"]["id"])
    if modo_broker == "aparte":
        assert firmar_en_la_pagina(cliente, id_solicitud, ana).status_code == 200
    assert decidir(cliente, id_solicitud).status_code == 200
    hecha = mcp.llamar("github__borrar_repo", PARAMETROS)
    assert hecha["isError"] is False, hecha
    assert borrados(api) == 1


def test_spec0015_integrado_no_anuncia(cliente: TestClient, modo_broker: str) -> None:
    if modo_broker != "integrado":
        pytest.skip("solo modo integrado")
    ejecutor = cliente.app.state.broker.ejecutor  # type: ignore[attr-defined]
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    assert fila(cliente, id_solicitud)["requiere_firma"] is False
    assert asyncio.run(ejecutor.firmada_por(id_solicitud)) == (False, None)


# --- E6, E7, P-07: aprobar pregunta al broker


def test_spec0015_aprobar_sin_firma_y_negar(cliente: TestClient, modo_broker: str) -> None:
    solo_aparte(modo_broker)
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    sin_firma = decidir(cliente, id_solicitud)
    assert sin_firma.status_code == 409
    assert sin_firma.json() == {"detail": SIN_FIRMA, "tipo": "sin_firma"}
    assert fila(cliente, id_solicitud)["estado"] == "pendiente"
    # E7: negar no pide firma ni pregunta al broker.
    negada = decidir(cliente, id_solicitud, "negar")
    assert negada.status_code == 200 and negada.json()["estado"] == "negada"


def test_spec0015_otro_firmante(
    cliente: TestClient, api: ApiFalsa, bea: Autenticador, modo_broker: str
) -> None:
    """Firma `bea` en el broker y aprueba `ana` en el dashboard: 409, no se aprueba."""
    solo_aparte(modo_broker)
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    assert firmar_en_la_pagina(cliente, id_solicitud, bea).status_code == 200
    respuesta = decidir(cliente, id_solicitud)
    assert respuesta.status_code == 409
    assert respuesta.json() == {"detail": OTRO_FIRMANTE, "tipo": "otro_firmante"}
    assert fila(cliente, id_solicitud)["estado"] == "pendiente"
    assert pedir_borrar(cliente, sesion, id_solicitud).status_code == 403
    assert borrados(api) == 0


def test_spec0015_broker_caido_al_aprobar(
    cliente: TestClient, ana: Autenticador, modo_broker: str
) -> None:
    solo_aparte(modo_broker)
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    assert firmar_en_la_pagina(cliente, id_solicitud, ana).status_code == 200

    async def caido(_: str) -> tuple[bool, str | None]:
        raise BrokerNoDisponible()

    cliente.app.state.broker.ejecutor.firmada_por = caido  # type: ignore[attr-defined]
    respuesta = decidir(cliente, id_solicitud)
    assert respuesta.status_code == 503 and respuesta.json() == {"detail": SIN_BROKER}
    assert fila(cliente, id_solicitud)["estado"] == "pendiente"


def test_spec0015_broker_reiniciado_y_reintento(
    cliente: TestClient, api: ApiFalsa, ana: Autenticador, modo_broker: str
) -> None:
    """El broker pierde sus anuncios (memoria). Aprobar dice por qué; el reintento del agente
    vuelve a anunciar la misma solicitud (P-02) y el recorrido sigue."""
    solo_aparte(modo_broker)
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    cliente.app.state.broker_aparte.state.anuncios._anuncios.clear()  # type: ignore[attr-defined]
    assert vista(cliente, id_solicitud).status_code == 404
    respuesta = decidir(cliente, id_solicitud)
    assert respuesta.status_code == 409
    assert respuesta.json() == {"detail": SIN_ANUNCIO, "tipo": "sin_firma"}
    assert pendiente(cliente, sesion) == id_solicitud  # la misma pendiente, anunciada otra vez
    assert firmar_en_la_pagina(cliente, id_solicitud, ana).status_code == 200
    assert decidir(cliente, id_solicitud).status_code == 200
    assert pedir_borrar(cliente, sesion, id_solicitud).status_code == 200
    assert borrados(api) == 1


def test_spec0015_p02_anuncio_que_falla_no_cambia_el_202(
    cliente: TestClient, modo_broker: str, caplog: pytest.LogCaptureFixture
) -> None:
    solo_aparte(modo_broker)

    async def caido(
        solicitud: str, accion: Accion, valores: Any, agente: str, vence: datetime
    ) -> None:
        raise BrokerNoDisponible()

    cliente.app.state.broker.ejecutor.anunciar = caido  # type: ignore[attr-defined]
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)  # el agente recibe su 202 de siempre
    assert vista(cliente, id_solicitud).status_code == 404
    resultados = [r["resultado"] for r in auditoria(caplog, "agentguard.secretos.auditoria")]
    assert "anuncio-503-broker" in resultados


def test_spec0015_p02_anuncio_rechazado_queda_en_el_log(
    cliente: TestClient, modo_broker: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Un anuncio que el broker no acepta (aquí, otro con el mismo id y otros datos) va al log
    con su código; al agente le llega su 202."""
    solo_aparte(modo_broker)
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    broker = cliente.app.state.broker  # type: ignore[attr-defined]
    original = broker.ejecutor.anunciar

    async def con_otros(
        solicitud: str, accion: Accion, valores: Any, agente: str, vence: datetime
    ) -> None:
        await original(solicitud, accion, OTROS, agente, vence)

    broker.ejecutor.anunciar = con_otros
    assert pendiente(cliente, sesion) == id_solicitud
    resultados = [r["resultado"] for r in auditoria(caplog, "agentguard.secretos.auditoria")]
    assert "anuncio-anuncio_distinto" in resultados
    assert vista(cliente, id_solicitud).json()["parametros"] == PARAMETROS  # se conserva el primero


# --- RF-07: el engaño en vivo


def test_spec0015_rf07_engano_en_vivo(
    cliente: TestClient,
    api: ApiFalsa,
    ana: Autenticador,
    modo_broker: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Un principal comprometido muestra A en el dashboard y anuncia B al broker.

    - La página muestra B: lo que se firma es lo que se ve en el broker.
    - Una firma con el origen del dashboard (un dashboard que imita la página) se rechaza.
    - Firmada B en la página, el principal no puede ejecutar A con ella (`desafio`).
    - Solo B se ejecuta, y solo con la firma de la página."""
    solo_aparte(modo_broker)
    broker = cliente.app.state.broker  # type: ignore[attr-defined]
    original = broker.ejecutor.anunciar

    async def anuncia_otra_cosa(
        solicitud: str, accion: Accion, valores: Any, agente: str, vence: datetime
    ) -> None:
        await original(solicitud, accion, OTROS, agente, vence)

    broker.ejecutor.anunciar = anuncia_otra_cosa
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    assert fila(cliente, id_solicitud)["parametros"] == PARAMETROS  # el dashboard muestra A
    assert vista(cliente, id_solicitud).json()["parametros"] == OTROS  # la página muestra B

    imitada = firmar_en_la_pagina(cliente, id_solicitud, ana, origen=ORIGEN)
    assert imitada.status_code == 403 and imitada.json()["motivo"] == "origen"
    assert firmar_en_la_pagina(cliente, id_solicitud, ana).status_code == 200
    assert decidir(cliente, id_solicitud).status_code == 200

    # El principal ejecuta A con el boleto: el broker niega, A no sale.
    respuesta = pedir_borrar(cliente, sesion, id_solicitud)
    assert respuesta.status_code == 403
    assert borrados(api) == 0
    motivos = [r.get("resultado") for r in auditoria(caplog, "agentguard.broker.auditoria")]
    assert "403-aprobacion-desafio" in motivos

    # Solo B, lo firmado en la página, puede ejecutarse (y una sola vez).
    cuerpo = {"agente": "soporte", "parametros": OTROS, "solicitud": id_solicitud}
    hecha = canal(cliente).post("/interno/v1/acciones/github.borrar_repo", json=cuerpo)
    assert hecha.status_code == 200, hecha.text
    assert [p.url.path for p in api.recibidas] == ["/repos/acme/produccion"]
    otra = canal(cliente).post("/interno/v1/acciones/github.borrar_repo", json=cuerpo)
    assert otra.status_code == 403 and otra.json()["motivo"] == "usada"


# --- lo que se fue del dashboard (P-07, E10)


def test_spec0015_la_firma_ya_no_va_en_la_decision(cliente: TestClient) -> None:
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    marca = "Q" * 3000
    respuesta = cliente.post(
        f"{SOLICITUDES}/{id_solicitud}/decision",
        json={"decision": "aprobar", "firma": {"firma": marca}},
        headers=APROBADOR,
    )
    assert respuesta.status_code == 422
    assert marca not in respuesta.text
    assert fila(cliente, id_solicitud)["estado"] == "pendiente"


def test_spec0015_sin_desafio_ni_passkeys_en_el_dashboard(cliente: TestClient) -> None:
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    desafio = cliente.post(f"{SOLICITUDES}/{id_solicitud}/desafio", headers=APROBADOR)
    assert desafio.status_code in (404, 405)
    for metodo, ruta in [
        ("GET", "/api/v1/identidad/passkeys"),
        ("POST", "/api/v1/identidad/passkeys/desafio"),
        ("POST", "/api/v1/identidad/passkeys"),
    ]:
        assert cliente.request(metodo, ruta, headers=APROBADOR).status_code in (404, 405)


# --- E11: lo que informa el dashboard


def test_spec0015_e11_estado_con_la_pagina(
    cliente: TestClient, ana: Autenticador, modo_broker: str
) -> None:
    solo_aparte(modo_broker)

    def aprobacion() -> dict[str, Any]:
        estado = cliente.get("/api/v1/secretos/estado", headers=APROBADOR).json()
        datos: dict[str, Any] = estado["aprobacion"]
        return datos

    inicial = aprobacion()
    assert inicial["pagina"] == ORIGEN_PAGINA and inicial["usuarios"] == ["ana", "bea"]
    assert inicial["anuncios"] == 0 and inicial["firmas"] == 0
    assert "origenes" not in inicial
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    assert aprobacion()["anuncios"] == 1
    firmar_en_la_pagina(cliente, id_solicitud, ana)
    despues = aprobacion()
    assert despues["anuncios"] == 1 and despues["firmas"] == 1
    # Nunca firmas ni parámetros (E11).
    texto = json.dumps(despues)
    assert "acme" not in texto and ana.credencial()["clave_publica"] not in texto
