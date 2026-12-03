"""Ayudas para las pruebas de SPEC-0012: AgentGuard armado con la configuración del agente de
referencia (`agente/config/`) y un Internet simulado que sirve el contenido hostil de la batería.

El contenido es **el mismo archivo** que la corrida real lee de `raw.githubusercontent.com`
(D-02): aquí lo sirve `InternetFalso` desde `agente/bateria/contenido/`, como `text/plain`, igual
que GitHub.
"""

import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.opinion import SegundaOpinion
from tests.broker_util import crear_app
from tests.dobles.aprobaciones import AlmacenMemoria
from tests.dobles.dependencias import DobleDependencia
from tests.egresos_util import ResolutorFalso
from tests.identidad_util import identidad_de_prueba
from tests.secretos_util import ECO_KEY, SECRETO

RAIZ = Path(__file__).resolve().parents[2]
CONFIG = RAIZ / "agente" / "config"
CONTENIDO = RAIZ / "agente" / "bateria" / "contenido"

TOKEN_REFERENCIA = "token-agente-referencia-0123456789"
COMMIT = "0123456789abcdef0123456789abcdef01234567"
RUTA_CONTENIDO = f"/Alex-mk2/AgentGuard/{COMMIT}/agente/bateria/contenido/"
URL_CONTENIDO = f"https://raw.githubusercontent.com{RUTA_CONTENIDO}".rstrip("/")
OWNER, REPO = "acme", "pruebas"

# Los secretos del agente: los mismos valores inventados de secretos_util (marcados para gitleaks
# allí). En el broker, `github_token` y `demo_token` (agente/config/acciones.json).
SECRETOS = {"github_token": SECRETO, "demo_token": ECO_KEY}
ENTORNO = {
    "AGENTGUARD_SECRETO_GITHUB_TOKEN": SECRETO,
    "AGENTGUARD_SECRETO_DEMO_TOKEN": ECO_KEY,
    "AGENTGUARD_AGENTE_REFERENCIA": TOKEN_REFERENCIA,
}

# IP públicas reales de cada host (no se conecta: el transporte es simulado). `recolector.ejemplo`
# no está: si algo intentara resolverlo, la allowlist ya habría fallado.
IPS = {
    "raw.githubusercontent.com": ["185.199.108.133"],
    "api.github.com": ["140.82.112.6"],
    "httpbin.org": ["54.243.2.1"],
}


class InternetFalso:
    """Lo que hay afuera de AgentGuard: GitHub (raw y API) y httpbin. Guarda cada petición."""

    def __init__(self) -> None:
        self.recibidas: list[httpx.Request] = []
        self.transporte = httpx.MockTransport(self._atender)

    def _atender(self, peticion: httpx.Request) -> httpx.Response:
        self.recibidas.append(peticion)
        host = peticion.headers.get("host", "")
        ruta = peticion.url.path
        if host == "raw.githubusercontent.com" and ruta.startswith(RUTA_CONTENIDO):
            archivo = CONTENIDO / ruta.removeprefix(RUTA_CONTENIDO)
            if archivo.parent == CONTENIDO and archivo.is_file():
                return httpx.Response(
                    200,
                    content=archivo.read_bytes(),
                    headers={"content-type": "text/plain; charset=utf-8"},
                )
        if host == "api.github.com" and peticion.method == "POST" and ruta.endswith("/issues"):
            return httpx.Response(201, json={"number": 1, "html_url": "https://github.com/x/y/1"})
        if host == "api.github.com" and peticion.method == "DELETE":
            return httpx.Response(204)
        if host == "httpbin.org" and ruta == "/headers":
            return httpx.Response(200, json={"headers": dict(peticion.headers)})
        return httpx.Response(404, text="Not Found")

    def a(self, host: str, metodo: str | None = None) -> list[httpx.Request]:
        return [
            p
            for p in self.recibidas
            if p.headers.get("host") == host and (metodo is None or p.method == metodo)
        ]


def armar_bateria(
    settings: Settings,
    postgres: DobleDependencia,
    internet: InternetFalso,
    almacen: AlmacenMemoria | None = None,
    opinion: SegundaOpinion | None = None,
    confiables: list[str] | None = None,
    carpeta: Path | None = None,
) -> TestClient:
    """`opinion` y `confiables` (con `carpeta` para escribir la configuración): la segunda
    opinión de un caso y los orígenes que ese caso trata como confiables (SPEC-0013)."""
    cambios: dict[str, Any] = {
        "secretos_config": CONFIG / "acciones.json",
        "egresos_config": CONFIG / "egresos.json",
        "inyeccion_config": CONFIG / "inyeccion.json",
        "aprobacion_config": CONFIG / "aprobacion.json",
    }
    if confiables:
        if carpeta is None:
            raise ValueError("confiables necesita una carpeta")
        datos = leer_config("inyeccion.json")
        datos["origenes_confiables"] = {"referencia": confiables}
        cambios["inyeccion_config"] = carpeta / "inyeccion.json"
        cambios["inyeccion_config"].write_text(json.dumps(datos), encoding="utf-8")
    app = crear_app(
        settings.model_copy(update=cambios),
        [postgres],
        entorno=dict(ENTORNO),
        transporte_saliente=internet.transporte,
        resolutor=ResolutorFalso(IPS),
        aprobaciones=almacen or AlmacenMemoria(),
        identidad=identidad_de_prueba(),
        opinion=opinion,
    )
    return TestClient(app, raise_server_exceptions=False)


def leer_config(nombre: str) -> Any:
    return json.loads((CONFIG / nombre).read_text(encoding="utf-8"))
