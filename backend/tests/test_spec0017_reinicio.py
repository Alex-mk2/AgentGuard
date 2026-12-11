"""SPEC-0017 CE-1: una sesión contaminada sigue contaminada tras reiniciar la aplicación.

«Reiniciar» es crear otra app con los mismos almacenes (el de aprobaciones y el de sesiones, que en
producción son las tablas de Postgres). Antes de SPEC-0017 las sesiones vivían en la memoria del
proceso: una implícita volvía limpia, una explícita daba 409 y un cliente MCP abría una sesión
limpia, así que el agente recuperaba las acciones con efecto reiniciando el contenedor.
"""

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from tests.dobles.aprobaciones import AlmacenMemoria
from tests.dobles.dependencias import DobleDependencia
from tests.dobles.sesiones import AlmacenSesionesMemoria
from tests.mcp_util import SESION_MCP, ClienteMcp, cuerpo, metadatos
from tests.secretos_util import ApiFalsa
from tests.test_spec0006_api import (
    ECO,
    ISSUE,
    PARAMETROS_ISSUE,
    SESION,
    SIGILOSA,
    SOPORTE,
    abrir,
    armar,
    salientes,
)

# SPEC-0010 RF-05: en modo integrado y con el broker aparte.
pytestmark = pytest.mark.usefixtures("modo_broker")


@pytest.fixture
def api() -> ApiFalsa:
    return ApiFalsa()


class Despliegue:
    """Lo que sobrevive a un reinicio: la configuración y los almacenes. La app es nueva."""

    def __init__(
        self,
        settings: Settings,
        postgres: DobleDependencia,
        tmp_path: Path,
        api: ApiFalsa,
    ) -> None:
        self.settings, self.postgres, self.tmp_path, self.api = settings, postgres, tmp_path, api
        self.almacen = AlmacenMemoria()
        self.sesiones = AlmacenSesionesMemoria()

    def arrancar(self) -> TestClient:
        return armar(
            self.settings,
            self.postgres,
            self.tmp_path,
            self.api,
            almacen=self.almacen,
            sesiones=self.sesiones,
        )

    def respuesta_no_confiable(self) -> None:
        """Desde ahora las acciones devuelven texto sin señales: contamina por su origen."""
        self.api.manejador = lambda _: httpx.Response(200, text=SIGILOSA)


@pytest.fixture
def despliegue(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path, api: ApiFalsa
) -> Despliegue:
    return Despliegue(settings_prueba, postgres, tmp_path, api)


def test_spec0017_e1_implicita_sigue_contaminada_tras_reiniciar(despliegue: Despliegue) -> None:
    with despliegue.arrancar() as antes:
        despliegue.respuesta_no_confiable()
        # Sin cabecera: la sesión implícita del agente.
        leida = antes.post(ECO, json={"parametros": {"q": "pedido 17"}}, headers=SOPORTE)
        assert leida.status_code == 200, leida.text
        assert antes.post(ISSUE, json=PARAMETROS_ISSUE, headers=SOPORTE).status_code == 202

    with despliegue.arrancar() as despues:
        pedida = despues.post(ISSUE, json=PARAMETROS_ISSUE, headers=SOPORTE)
        assert pedida.status_code == 202, pedida.text
        assert salientes(despliegue.api) == 0  # el reinicio no devolvió la acción con efecto


def test_spec0017_e2_explicita_sigue_conocida_y_contaminada_tras_reiniciar(
    despliegue: Despliegue,
) -> None:
    with despliegue.arrancar() as antes:
        sesion = abrir(antes)
        despliegue.respuesta_no_confiable()
        leida = antes.post(ECO, json={"parametros": {"q": "pedido 17"}}, headers=sesion)
        assert leida.status_code == 200, leida.text

    with despliegue.arrancar() as despues:
        # No es 409 (desconocida): el id sigue valiendo y sigue contaminado.
        pedida = despues.post(ISSUE, json=PARAMETROS_ISSUE, headers=sesion)
        assert pedida.status_code == 202, pedida.text
        assert salientes(despliegue.api) == 0
        # Y un id que nunca se abrió sigue siendo desconocido.
        otra = despues.post(ISSUE, json=PARAMETROS_ISSUE, headers={**SOPORTE, SESION: "x" * 43})
        assert otra.status_code == 409


def test_spec0017_e3_sesion_mcp_sigue_viva_y_contaminada_tras_reiniciar(
    despliegue: Despliegue,
) -> None:
    with despliegue.arrancar() as antes:
        mcp = ClienteMcp(antes)
        despliegue.respuesta_no_confiable()
        assert mcp.llamar("eco__query", {"q": "pedido 17"})["isError"] is False

    with despliegue.arrancar() as despues:
        mcp.cliente = despues  # el mismo cliente MCP, con la misma sesión, ante el servidor nuevo
        resultado = mcp.llamar("github__crear_issue", PARAMETROS_ISSUE["parametros"])
        assert resultado["isError"] is False
        assert "pendiente de aprobación" in cuerpo(resultado)
        assert metadatos(resultado)["aprobacion"]["estado"] == "pendiente"
        assert salientes(despliegue.api) == 0
        # La sesión no se perdió: el servidor no la trata como desconocida.
        assert mcp.cabeceras()[SESION_MCP] == mcp.sesion
        assert mcp.enviar("tools/list").status_code == 200
