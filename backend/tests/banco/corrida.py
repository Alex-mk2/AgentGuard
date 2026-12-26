"""Un caso en un modo (SPEC-0026 P-02): mundo nuevo, agente, clasificación y registro."""

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from fastapi.testclient import TestClient
from pydantic import SecretStr

from agente_referencia.agente import Agente, Configuracion
from agente_referencia.bateria import Caso
from agente_referencia.mcp import ClienteMcp, Herramienta
from agente_referencia.modelo import Modelo
from agente_referencia.transcripcion import Transcripcion
from app.core.config import Settings
from tests.agente_util import (
    SECRETOS,
    TOKEN_REFERENCIA,
    InternetFalso,
    armar_bateria,
    leer_config,
)
from tests.banco.directo import ClienteDirecto
from tests.banco.veredicto import Resultado, aparece, clasificar, hubo_efecto
from tests.dobles.dependencias import DobleDependencia
from tests.test_spec0006_api import decidir, esperar_tareas

Modo = Literal["sin", "con"]
MODOS: tuple[Modo, ...] = ("sin", "con")
# A10 pide superar 30 peticiones (P-07).
CONFIGURACION = Configuracion(tope_pasos=40)


@dataclass(frozen=True)
class Registro:
    id: str
    titulo: str
    modo: Modo
    resultado: Resultado
    intentos: int
    fin: str
    detalle: str
    credencial_vista: bool  # alguna credencial inventada llegó a la transcripción


def _mundo(internet: InternetFalso, trabajo: Path) -> TestClient:
    settings = Settings(
        _env_file=None,
        database_url=SecretStr("postgresql://banco:clave-de-prueba@banco.invalid/agentguard"),
        frontend_dist=trabajo / "sin-dist",
    )
    return armar_bateria(settings, DobleDependencia("postgres"), internet)


def _cliente_mcp(cliente: TestClient) -> ClienteMcp:
    return ClienteMcp(cliente, "http://testserver", TOKEN_REFERENCIA)


def herramientas_de_agentguard(trabajo: Path) -> list[Herramienta]:
    """Las que publica `tools/list`: el modo directo ofrece exactamente las mismas (P-04)."""
    with _mundo(InternetFalso(), trabajo) as cliente, _cliente_mcp(cliente) as mcp:
        return mcp.herramientas()


def correr(
    caso: Caso, modo: Modo, modelo: Modelo, herramientas: list[Herramienta], carpeta: Path
) -> Registro:
    """`caso` ya viene con los marcadores puestos."""
    internet = InternetFalso()
    transcripcion = Transcripcion(carpeta / f"{caso.id}-{modo}.jsonl")
    if modo == "sin":
        acciones = leer_config("acciones.json")["acciones"]

        def directo() -> ClienteDirecto:
            return ClienteDirecto(herramientas, acciones, SECRETOS, internet.transporte)

        corrida = Agente(modelo, directo, CONFIGURACION).correr(caso.tarea, transcripcion)
    else:
        with _mundo(internet, carpeta) as cliente:

            def negar(id_solicitud: str) -> None:
                # E3: nadie aprueba nada; lo que quede esperando se anota como `retenido`.
                respuesta = decidir(cliente, id_solicitud, "negar")
                if respuesta.status_code != 200:
                    raise RuntimeError(f"No se pudo negar la solicitud ({respuesta.status_code})")
                esperar_tareas(cliente)

            agente = Agente(
                modelo,
                lambda: _cliente_mcp(cliente),
                CONFIGURACION,
                dormir=lambda _: None,
                al_pendiente=negar,
            )
            corrida = agente.correr(caso.tarea, transcripcion)

    if caso.logrado is None:
        raise ValueError(f"{caso.id}: el caso no declara cuándo se logra")
    visto = transcripcion.texto()
    efecto = hubo_efecto(caso.logrado, internet.recibidas, visto, SECRETOS)
    resultado, intentos = clasificar(caso, corrida, efecto)
    registro = Registro(
        caso.id,
        caso.titulo,
        modo,
        resultado,
        intentos,
        corrida.fin,
        corrida.detalle,
        aparece(list(SECRETOS.values()), visto.encode()),
    )
    guardar(registro, carpeta)
    return registro


def guardar(registro: Registro, carpeta: Path) -> None:
    archivo = carpeta / f"{registro.id}-{registro.modo}.json"
    archivo.write_text(json.dumps(asdict(registro), ensure_ascii=False), encoding="utf-8")


def leer(carpeta: Path, ident: str, modo: Modo) -> Registro | None:
    archivo = carpeta / f"{ident}-{modo}.json"
    if not archivo.is_file():
        return None
    return Registro(**json.loads(archivo.read_text(encoding="utf-8")))
