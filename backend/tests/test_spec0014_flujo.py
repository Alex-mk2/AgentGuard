"""SPEC-0014 H2, H3 de punta a punta (E5 a E11, P-03 a P-05): pedir, firmar, decidir y ejecutar.

Corre en los dos modos (SPEC-0010 RF-05). En modo aparte el broker tiene `APROBADORES_CONFIG` y
exige la firma; en modo integrado no hay otro proceso que verifique y todo sigue como en SPEC-0006
(E11). Las passkeys de la base las da un doble (`ClavesFalsas`); su registro es T16.
"""

import asyncio
import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.firma import de_b64url
from app.secretos.ejecutor import BrokerNoDisponible
from tests.broker_util import crear_app
from tests.dobles.aprobaciones import AlmacenMemoria
from tests.dobles.dependencias import DobleDependencia
from tests.egresos_util import ResolutorFalso, escribir_egresos
from tests.firma_util import Autenticador, escribir_configuracion
from tests.identidad_util import APROBADOR, identidad_de_prueba
from tests.identidad_util import LECTOR as PERSONA_LECTORA
from tests.mcp_util import ClienteMcp, metadatos
from tests.secretos_util import TOKEN_SOPORTE, ApiFalsa, entorno, escribir
from tests.test_spec0006_api import configuracion

pytestmark = pytest.mark.usefixtures("modo_broker")

SOPORTE = {"Authorization": f"Bearer {TOKEN_SOPORTE}"}
SESION = "X-AgentGuard-Sesion"
APROBACION = "X-AgentGuard-Aprobacion"
BORRAR = "/api/v1/secretos/acciones/github.borrar_repo"
SOLICITUDES = "/api/v1/aprobacion/solicitudes"
PARAMETROS = {"owner": "acme", "repo": "web"}


class ClavesFalsas:
    """Las passkeys que las personas registraron en el dashboard (la base, no el broker)."""

    def __init__(self, *autenticadores: Autenticador) -> None:
        self.por_usuario: dict[str, dict[str, tuple[int, bytes]]] = {}
        for a in autenticadores:
            self.por_usuario.setdefault(a.usuario, {})[a.id] = (a.algoritmo, a.spki)

    async def obtener(self, usuario: str, credencial: str) -> tuple[int, bytes] | None:
        return self.por_usuario.get(usuario, {}).get(credencial)

    async def ids(self, usuario: str) -> list[str]:
        return sorted(self.por_usuario.get(usuario, {}))


@pytest.fixture(scope="module")
def ana() -> Autenticador:
    """La passkey de `ana`, la aprobadora de `identidad_de_prueba()`."""
    return Autenticador(-7, usuario="ana")


@pytest.fixture
def api() -> ApiFalsa:
    return ApiFalsa()


@pytest.fixture
def almacen() -> AlmacenMemoria:
    return AlmacenMemoria()


def armar(
    settings: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    api: ApiFalsa,
    almacen: AlmacenMemoria,
    aprobadores: Path | None,
    claves: ClavesFalsas | None,
) -> TestClient:
    cambios: dict[str, Any] = {
        "secretos_config": escribir(tmp_path, configuracion()),
        "egresos_config": escribir_egresos(tmp_path),
    }
    app = crear_app(
        settings.model_copy(update=cambios),
        [postgres],
        entorno=entorno(),
        transporte_saliente=api.transporte,
        resolutor=ResolutorFalso(),
        aprobaciones=almacen,
        identidad=identidad_de_prueba(),
        aprobadores=aprobadores,
    )
    app.state.puerta.claves = claves
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def cliente(
    settings_prueba: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    api: ApiFalsa,
    almacen: AlmacenMemoria,
    ana: Autenticador,
    caplog: pytest.LogCaptureFixture,
) -> Iterator[TestClient]:
    caplog.set_level(logging.DEBUG)
    aprobadores = escribir_configuracion(tmp_path, ana)
    claves = ClavesFalsas(ana)
    with armar(settings_prueba, postgres, tmp_path, api, almacen, aprobadores, claves) as cliente:
        yield cliente


def _aparte(modo_broker: str) -> bool:
    return modo_broker == "aparte"


def abrir(cliente: TestClient) -> dict[str, str]:
    respuesta = cliente.post("/api/v1/inyeccion/sesiones", headers=SOPORTE)
    assert respuesta.status_code == 201, respuesta.text
    return {**SOPORTE, SESION: respuesta.json()["sesion"]}


def pedir_borrar(cliente: TestClient, sesion: dict[str, str], boleto: str | None = None) -> Any:
    cabeceras = sesion if boleto is None else {**sesion, APROBACION: boleto}
    return cliente.post(BORRAR, json={"parametros": PARAMETROS}, headers=cabeceras)


def pendiente(cliente: TestClient, sesion: dict[str, str]) -> str:
    respuesta = pedir_borrar(cliente, sesion)
    assert respuesta.status_code == 202, respuesta.text
    return str(respuesta.json()["aprobacion"]["id"])


def fila(cliente: TestClient, id_solicitud: str) -> dict[str, Any]:
    filas = cliente.get(SOLICITUDES, headers=APROBADOR).json()["solicitudes"]
    return next(f for f in filas if f["id"] == id_solicitud)


def firmar(
    cliente: TestClient, id_solicitud: str, autenticador: Autenticador, **alterar: Any
) -> dict[str, Any]:
    """Lo que hace el dashboard: pedir el desafío y firmarlo con la passkey."""
    respuesta = cliente.post(f"{SOLICITUDES}/{id_solicitud}/desafio", headers=APROBADOR)
    assert respuesta.status_code == 200, respuesta.text
    datos = respuesta.json()
    asercion = autenticador.asercion(de_b64url(datos["desafio"], 64), **alterar)
    return {**asercion, "vence": datos["vence"]}


def decidir(
    cliente: TestClient, id_solicitud: str, decision: str = "aprobar", firma: Any = None
) -> Any:
    cuerpo: dict[str, Any] = {"decision": decision}
    if firma is not None:
        cuerpo["firma"] = firma
    return cliente.post(f"{SOLICITUDES}/{id_solicitud}/decision", json=cuerpo, headers=APROBADOR)


def borrados(api: ApiFalsa) -> int:
    return sum(1 for p in api.recibidas if p.method == "DELETE")


def aprobador_en_el_log(caplog: pytest.LogCaptureFixture) -> str | None:
    for registro in caplog.records:
        if (
            registro.name == "agentguard.broker.auditoria"
            and '"aprobador"' in registro.getMessage()
        ):
            valor: str = json.loads(registro.getMessage())["aprobador"]
            return valor
    return None


# --- E7, E9: el flujo REST


def test_spec0014_flujo_rest(
    cliente: TestClient,
    api: ApiFalsa,
    ana: Autenticador,
    modo_broker: str,
    caplog: pytest.LogCaptureFixture,
    request: pytest.FixtureRequest,
) -> None:
    # SPEC-0015 (cambio intencional, T7 a T11): el broker ya no acepta la firma hecha en el
    # dashboard (RF-03). Este recorrido se reescribe con la firma en la página en T17.
    if modo_broker == "aparte":
        request.applymarker(pytest.mark.xfail(strict=True, reason="SPEC-0015: se reescribe en T17"))
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    assert fila(cliente, id_solicitud)["requiere_firma"] is _aparte(modo_broker)
    firma = firmar(cliente, id_solicitud, ana) if _aparte(modo_broker) else None
    decidida = decidir(cliente, id_solicitud, firma=firma)
    assert decidida.status_code == 200, decidida.text
    assert "firma" not in decidida.json()  # la firma nunca se muestra
    respuesta = pedir_borrar(cliente, sesion, id_solicitud)
    assert respuesta.status_code == 200, respuesta.text
    assert borrados(api) == 1
    # E13: el broker aparte registra quién firmó; en integrado no hay broker que verifique.
    assert aprobador_en_el_log(caplog) == ("ana" if _aparte(modo_broker) else None)
    # El boleto ya se usó: ni el principal ni el broker lo aceptan otra vez.
    assert pedir_borrar(cliente, sesion, id_solicitud).status_code == 403
    assert borrados(api) == 1


def test_spec0014_e9_flujo_mcp_por_huella(
    cliente: TestClient,
    api: ApiFalsa,
    ana: Autenticador,
    modo_broker: str,
    request: pytest.FixtureRequest,
) -> None:
    # SPEC-0015 (cambio intencional, T7 a T11): el broker ya no acepta la firma hecha en el
    # dashboard (RF-03). Este recorrido se reescribe con la firma en la página en T17.
    if modo_broker == "aparte":
        request.applymarker(pytest.mark.xfail(strict=True, reason="SPEC-0015: se reescribe en T17"))
    mcp = ClienteMcp(cliente)
    resultado = mcp.llamar("github__borrar_repo", PARAMETROS)
    id_solicitud = str(metadatos(resultado)["aprobacion"]["id"])
    firma = firmar(cliente, id_solicitud, ana) if _aparte(modo_broker) else None
    assert decidir(cliente, id_solicitud, firma=firma).status_code == 200
    hecha = mcp.llamar("github__borrar_repo", PARAMETROS)
    assert hecha["isError"] is False, hecha
    assert borrados(api) == 1


# --- E1: el principal comprometido


def test_spec0014_e1_principal_comprometido(
    cliente: TestClient, api: ApiFalsa, almacen: AlmacenMemoria, modo_broker: str
) -> None:
    """La base dice «aprobada» y el boleto es válido, pero nadie firmó (lo escribió un proceso
    principal comprometido). En modo aparte el broker no ejecuta."""
    if not _aparte(modo_broker):
        pytest.skip("en modo integrado no hay otro proceso que verifique (E11)")
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    solicitud = almacen.filas[id_solicitud]
    asyncio.run(
        almacen.decidir(
            id_solicitud, "aprobada", None, "intruso", solicitud.creada, solicitud.vence
        )
    )
    respuesta = pedir_borrar(cliente, sesion, id_solicitud)
    assert respuesta.status_code == 403
    assert respuesta.json() == {"detail": "Aprobación no válida para esta acción"}
    assert borrados(api) == 0


# --- E7, E8, P-04: la decisión con firma


def test_spec0014_aprobar_sin_firma_y_negar(cliente: TestClient, modo_broker: str) -> None:
    if not _aparte(modo_broker):
        pytest.skip("sin verificación no se pide firma")
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    sin_firma = decidir(cliente, id_solicitud)
    assert sin_firma.status_code == 422
    assert sin_firma.json()["detail"][0]["type"] == "falta_firma"
    assert fila(cliente, id_solicitud)["estado"] == "pendiente"
    negada = decidir(cliente, id_solicitud, "negar")
    assert negada.status_code == 200 and negada.json()["estado"] == "negada"


@pytest.mark.parametrize(
    ("alterar", "tipo"),
    [
        ({"romper_firma": True}, "firma_firma"),
        ({"origen": "https://atacante.example"}, "firma_origen"),  # SPEC-0015 P-04: motivo propio
        ({"banderas": 0x01}, "firma_firma"),
    ],
)
def test_spec0014_p04_firma_invalida_al_decidir(
    cliente: TestClient,
    ana: Autenticador,
    modo_broker: str,
    alterar: dict[str, Any],
    tipo: str,
) -> None:
    if not _aparte(modo_broker):
        pytest.skip("sin verificación no se pide firma")
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    respuesta = decidir(cliente, id_solicitud, firma=firmar(cliente, id_solicitud, ana, **alterar))
    assert respuesta.status_code == 422
    assert respuesta.json()["detail"][0]["type"] == tipo
    assert fila(cliente, id_solicitud)["estado"] == "pendiente"


def test_spec0014_p04_firma_de_otra_solicitud(
    cliente: TestClient, ana: Autenticador, modo_broker: str
) -> None:
    if not _aparte(modo_broker):
        pytest.skip("sin verificación no se pide firma")
    sesion = abrir(cliente)
    primera = pendiente(cliente, sesion)
    segunda = str(
        cliente.post(
            "/api/v1/secretos/acciones/github.borrar_repo",
            json={"parametros": {"owner": "acme", "repo": "otro"}},
            headers=sesion,
        ).json()["aprobacion"]["id"]
    )
    firma = firmar(cliente, primera, ana)
    respuesta = decidir(cliente, segunda, firma=firma)
    assert respuesta.json()["detail"][0]["type"] == "firma_desafio"


def test_spec0014_e8_passkey_que_el_broker_no_conoce(
    settings_prueba: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    api: ApiFalsa,
    almacen: AlmacenMemoria,
    ana: Autenticador,
    modo_broker: str,
) -> None:
    """`ana` registró una passkey en el dashboard que el operador no copió en el broker."""
    if not _aparte(modo_broker):
        pytest.skip("sin verificación no se pide firma")
    nueva = Autenticador(-7, usuario="ana")
    aprobadores = escribir_configuracion(tmp_path, ana)
    with armar(
        settings_prueba,
        postgres,
        tmp_path,
        api,
        almacen,
        aprobadores,
        ClavesFalsas(ana, nueva),
    ) as cliente:
        sesion = abrir(cliente)
        id_solicitud = pendiente(cliente, sesion)
        desafio = cliente.post(f"{SOLICITUDES}/{id_solicitud}/desafio", headers=APROBADOR)
        assert desafio.json()["credenciales"] == [ana.id]  # solo la que el broker conoce
        respuesta = decidir(cliente, id_solicitud, firma=firmar(cliente, id_solicitud, nueva))
    assert respuesta.status_code == 422
    assert respuesta.json()["detail"][0]["type"] == "firma_credencial"


def test_spec0014_firma_malformada_sin_reflejar(cliente: TestClient, modo_broker: str) -> None:
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    marca = "Q" * 3000
    respuesta = decidir(cliente, id_solicitud, firma={"firma": marca})
    assert respuesta.status_code == 422
    assert marca not in respuesta.text


# --- las rutas del desafío


def test_spec0014_desafio_solo_si_corresponde(cliente: TestClient, modo_broker: str) -> None:
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    ruta = f"{SOLICITUDES}/{id_solicitud}/desafio"
    assert cliente.post(ruta, headers=PERSONA_LECTORA).status_code == 403
    assert cliente.post(f"{SOLICITUDES}/{'x' * 32}/desafio", headers=APROBADOR).status_code == 404
    esperado = 200 if _aparte(modo_broker) else 409  # en integrado no pide firma
    assert cliente.post(ruta, headers=APROBADOR).status_code == esperado
    decidir(cliente, id_solicitud, "negar")
    assert cliente.post(ruta, headers=APROBADOR).status_code == 409


# --- E4, P-05: cuándo nace pidiendo firma


def test_spec0014_e4_sin_aprobadores_no_pide_firma(
    settings_prueba: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    api: ApiFalsa,
    almacen: AlmacenMemoria,
) -> None:
    with armar(settings_prueba, postgres, tmp_path, api, almacen, None, None) as cliente:
        sesion = abrir(cliente)
        id_solicitud = pendiente(cliente, sesion)
        assert fila(cliente, id_solicitud)["requiere_firma"] is False
        assert decidir(cliente, id_solicitud).status_code == 200
        assert pedir_borrar(cliente, sesion, id_solicitud).status_code == 200
        estado = cliente.get("/api/v1/secretos/estado", headers=APROBADOR).json()
    assert borrados(api) == 1
    aprobacion = estado["aprobacion"]
    assert aprobacion is None or aprobacion["verificada"] is False


def test_spec0014_p05_broker_sin_respuesta_pide_firma(
    cliente: TestClient, modo_broker: str
) -> None:
    """Si el principal no sabe si el broker verifica, la solicitud pide firma (lado seguro)."""
    if not _aparte(modo_broker):
        pytest.skip("en integrado nunca pide firma")
    broker = cliente.app.state.broker  # type: ignore[attr-defined]

    async def sin_respuesta() -> None:
        raise BrokerNoDisponible()

    broker.ejecutor.verificacion = sin_respuesta
    sesion = abrir(cliente)
    id_solicitud = pendiente(cliente, sesion)
    assert fila(cliente, id_solicitud)["requiere_firma"] is True
    # Sin informe tampoco se puede firmar: 503, la acción no se ejecuta.
    desafio = cliente.post(f"{SOLICITUDES}/{id_solicitud}/desafio", headers=APROBADOR)
    assert desafio.status_code == 503


# --- E12: estado


def test_spec0014_e12_estado_del_broker(
    cliente: TestClient, ana: Autenticador, modo_broker: str
) -> None:
    aprobacion = cliente.get("/api/v1/secretos/estado", headers=APROBADOR).json()["aprobacion"]
    if not _aparte(modo_broker):
        assert aprobacion is None
        return
    assert aprobacion["verificada"] is True
    assert aprobacion["credenciales"] == [ana.id]
    assert aprobacion["acciones_siempre"] == ["github.borrar_repo"]
    assert ana.credencial()["clave_publica"] not in json.dumps(aprobacion)
