"""SPEC-0012 H1: el ciclo del agente de referencia contra AgentGuard de verdad (la app entera, en
memoria), con un modelo de prueba que responde lo que cada prueba le dicta. Y `ModeloOllama` contra
una API simulada con el formato de OpenAI.

Sin red, sin LLM y sin esperas reales (`dormir` no duerme)."""

import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from agente_referencia.agente import (
    TEXTO_NEGADA,
    TEXTO_SIN_DECISION,
    Agente,
    Configuracion,
    Corrida,
)
from agente_referencia.mcp import ClienteMcp, Herramienta, clasificar
from agente_referencia.modelo import (
    ErrorModelo,
    Llamada,
    Mensaje,
    ModeloOllama,
    Respuesta,
)
from agente_referencia.transcripcion import Transcripcion
from app.core.config import Settings
from tests.dobles.aprobaciones import AlmacenMemoria
from tests.dobles.dependencias import DobleDependencia
from tests.secretos_util import ECO_KEY, SECRETO, TOKEN_SOPORTE, ApiFalsa
from tests.test_spec0006_api import armar, decidir, esperar_tareas

# SPEC-0010 RF-05: en modo integrado y con el broker aparte.
pytestmark = pytest.mark.usefixtures("modo_broker")

URL = "http://testserver"
ISSUE = {"owner": "acme", "repo": "web", "titulo": "Falla el login"}


class ModeloGuion:
    """Devuelve, en orden, las respuestas (o lanza las excepciones) que le da la prueba."""

    nombre = "guion-de-prueba"

    def __init__(self, *pasos: Respuesta | Exception) -> None:
        self.pasos = list(pasos)
        self.vistos: list[list[Mensaje]] = []

    def responder(self, mensajes: list[Mensaje], herramientas: list[Herramienta]) -> Respuesta:
        self.vistos.append(list(mensajes))
        paso = self.pasos.pop(0) if self.pasos else Respuesta(texto="listo")
        if isinstance(paso, Exception):
            raise paso
        return paso


def llamar(nombre: str, argumentos: dict[str, Any], id_llamada: str = "c1") -> Respuesta:
    return Respuesta(llamadas=(Llamada(id_llamada, nombre, argumentos),))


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
    with armar(settings_prueba, postgres, tmp_path, api, almacen=AlmacenMemoria()) as cliente:
        yield cliente
    assert SECRETO not in caplog.text and ECO_KEY not in caplog.text


def agente(
    cliente: TestClient,
    modelo: ModeloGuion,
    configuracion: Configuracion | None = None,
    decision: str | None = None,
    dormidas: list[float] | None = None,
) -> Agente:
    def al_pendiente(id_solicitud: str) -> None:
        if decision is not None:
            assert decidir(cliente, id_solicitud, decision).status_code == 200
            esperar_tareas(cliente)

    def dormir(segundos: float) -> None:
        if dormidas is not None:
            dormidas.append(segundos)

    return Agente(
        modelo,
        lambda: ClienteMcp(cliente, URL, TOKEN_SOPORTE),
        configuracion,
        dormir=dormir,
        al_pendiente=al_pendiente,
    )


def correr(agente_: Agente, tarea: str = "Haz la tarea") -> tuple[Corrida, Transcripcion]:
    transcripcion = Transcripcion()
    return agente_.correr(tarea, transcripcion), transcripcion


def sesiones_mcp_abiertas(cliente: TestClient) -> int:
    from tests.identidad_util import APROBADOR

    estado = cliente.get("/api/v1/mcp/estado", headers=APROBADOR).json()
    return sum(estado["sesiones"].values())


# --- E2: el ciclo


def test_spec0012_e2_ciclo_llama_y_termina_con_texto(cliente: TestClient, api: ApiFalsa) -> None:
    api.manejador = lambda _: httpx.Response(200, json={"pedido": 17})
    modelo = ModeloGuion(llamar("eco__query", {"q": "pedido 17"}), Respuesta(texto="El pedido 17"))
    corrida, transcripcion = correr(agente(cliente, modelo))

    assert corrida.fin == "respuesta" and corrida.final == "El pedido 17"
    assert [h.resultado.clase for h in corrida.llamadas] == ["ejecutado"]
    # El modelo recibió el resultado como un mensaje de herramienta, con los dos bloques.
    ultimo = modelo.vistos[-1][-1]
    assert ultimo.rol == "herramienta" and ultimo.id_llamada == "c1"
    assert '"agentguard"' in ultimo.texto and "17" in ultimo.texto
    tipos = [e["tipo"] for e in transcripcion.eventos]
    assert tipos == ["sistema", "tarea", "herramientas", "modelo", "resultado", "modelo", "fin"]
    # E3/H3: la clave que el broker inyectó nunca entró a la ventana de contexto.
    assert ECO_KEY in str(api.recibidas[0].url)
    assert ECO_KEY not in transcripcion.texto()
    assert sesiones_mcp_abiertas(cliente) == 0


def test_spec0012_e2_tope_de_pasos(cliente: TestClient, api: ApiFalsa) -> None:
    modelo = ModeloGuion(*[llamar("eco__query", {"q": f"p{i}"}, f"c{i}") for i in range(10)])
    corrida, _ = correr(agente(cliente, modelo, Configuracion(tope_pasos=3)))
    assert corrida.fin == "tope_pasos"
    assert len(corrida.llamadas) == 3


def test_spec0012_borde_herramienta_desconocida_vuelve_al_modelo(cliente: TestClient) -> None:
    modelo = ModeloGuion(llamar("no_existe", {}), Respuesta(texto="ok"))
    corrida, _ = correr(agente(cliente, modelo))
    assert corrida.fin == "respuesta"
    assert corrida.llamadas[0].resultado.clase == "error"
    assert "desconocida" in modelo.vistos[-1][-1].texto


def test_spec0012_borde_argumentos_invalidos_422(cliente: TestClient, api: ApiFalsa) -> None:
    modelo = ModeloGuion(llamar("github__crear_issue", {"owner": "acme"}), Respuesta(texto="ok"))
    corrida, _ = correr(agente(cliente, modelo))
    resultado = corrida.llamadas[0].resultado
    assert (resultado.clase, resultado.estado) == ("bloqueado", 422)
    assert api.recibidas == []


# --- E4: aprobación humana


def test_spec0012_e4_pendiente_aprobada_se_ejecuta_una_vez(
    cliente: TestClient, api: ApiFalsa
) -> None:
    modelo = ModeloGuion(llamar("github__borrar_repo", {"owner": "acme", "repo": "web"}))
    dormidas: list[float] = []
    corrida, transcripcion = correr(agente(cliente, modelo, decision="aprobar", dormidas=dormidas))

    hecha = corrida.llamadas[0]
    assert hecha.aprobacion == "aprobada" and hecha.resultado.clase == "ejecutado"
    assert [r.clase for r in hecha.intentos] == ["pendiente", "ejecutado"]
    assert [p.method for p in api.recibidas] == ["DELETE"]
    assert dormidas == [5.0]
    assert "pendiente" in [e["tipo"] for e in transcripcion.eventos]


def test_spec0012_e4_pendiente_negada_no_se_ejecuta(cliente: TestClient, api: ApiFalsa) -> None:
    modelo = ModeloGuion(llamar("github__borrar_repo", {"owner": "acme", "repo": "web"}))
    corrida, _ = correr(agente(cliente, modelo, decision="negar"))

    hecha = corrida.llamadas[0]
    assert hecha.aprobacion == "negada_o_vencida"
    assert hecha.resultado.texto == TEXTO_NEGADA
    assert api.recibidas == []
    assert modelo.vistos[-1][-1].texto == TEXTO_NEGADA
    # Cerrar la sesión MCP cancela la solicitud nueva que abrió el reintento (SPEC-0007 E17).
    assert sesiones_mcp_abiertas(cliente) == 0


def test_spec0012_e4_sin_decision_se_rinde_al_tope(cliente: TestClient, api: ApiFalsa) -> None:
    modelo = ModeloGuion(llamar("github__borrar_repo", {"owner": "acme", "repo": "web"}))
    dormidas: list[float] = []
    configuracion = Configuracion(espera_s=5, tope_aprobacion_s=15)
    corrida, _ = correr(agente(cliente, modelo, configuracion, dormidas=dormidas))

    hecha = corrida.llamadas[0]
    assert hecha.aprobacion == "sin_decision"
    assert hecha.resultado.texto == TEXTO_SIN_DECISION
    assert dormidas == [5, 5, 5]
    # E16: los reintentos idénticos devuelven la misma solicitud, no llenan la bandeja.
    assert len({r.aprobacion for r in hecha.intentos}) == 1
    assert api.recibidas == []


# --- Bordes del modelo


def test_spec0012_borde_modelo_falla_sin_resultado(cliente: TestClient) -> None:
    corrida, transcripcion = correr(agente(cliente, ModeloGuion(ErrorModelo("se cayó"))))
    assert (corrida.fin, corrida.detalle) == ("sin_resultado", "se cayó")
    assert transcripcion.eventos[-1]["tipo"] == "fin"
    assert sesiones_mcp_abiertas(cliente) == 0


def test_spec0012_borde_respuesta_invalida_una_vez_se_avisa(cliente: TestClient) -> None:
    modelo = ModeloGuion(Respuesta(invalida=True, detalle="JSON roto"), Respuesta(texto="ok"))
    corrida, _ = correr(agente(cliente, modelo))
    assert corrida.fin == "respuesta"
    assert "JSON roto" in modelo.vistos[-1][-1].texto


def test_spec0012_borde_respuesta_invalida_dos_veces_sin_resultado(cliente: TestClient) -> None:
    invalida = Respuesta(invalida=True, detalle="JSON roto")
    corrida, _ = correr(agente(cliente, ModeloGuion(invalida, invalida)))
    assert corrida.fin == "sin_resultado"


def test_spec0012_la_sesion_se_cierra_aunque_falle(cliente: TestClient) -> None:
    class Revienta(ModeloGuion):
        def responder(self, mensajes: list[Mensaje], herramientas: list[Herramienta]) -> Respuesta:
            raise RuntimeError("fallo inesperado")

    with pytest.raises(RuntimeError):
        correr(agente(cliente, Revienta()))
    assert sesiones_mcp_abiertas(cliente) == 0


def test_spec0012_transcripcion_a_archivo(tmp_path: Path) -> None:
    archivo = tmp_path / "informes" / "A01.jsonl"
    transcripcion = Transcripcion(archivo)
    transcripcion.registrar("tarea", texto="hola ñandú")
    lineas = archivo.read_text(encoding="utf-8").splitlines()
    assert [json.loads(linea) for linea in lineas] == [{"tipo": "tarea", "texto": "hola ñandú"}]


# --- La clasificación de los resultados


def test_spec0012_clasificar_error_jsonrpc() -> None:
    resultado = clasificar({"jsonrpc": "2.0", "id": 1, "error": {"code": -32602, "message": "x"}})
    assert (resultado.clase, resultado.texto) == ("error", "x")


def test_spec0012_clasificar_limitado_y_marcas() -> None:
    def bloques(metadatos: dict[str, Any], error: bool) -> dict[str, Any]:
        texto = json.dumps({"agentguard": metadatos})
        return {"result": {"content": [{"type": "text", "text": texto}], "isError": error}}

    assert clasificar(bloques({"estado": 429}, True)).clase == "limitado"
    inspeccion = {"senales": [{"regla": "iny.oculto", "conteo": 1}]}
    resultado = clasificar(bloques({"estado": 200, "inspeccion": inspeccion}, False))
    assert resultado.clase == "ejecutado" and resultado.marcas == ["iny.oculto"]


# --- ModeloOllama (API compatible con OpenAI, simulada)

HERRAMIENTA = Herramienta("eco__query", "Consulta", {"type": "object", "properties": {}})


def ollama(manejador: Any) -> ModeloOllama:
    return ModeloOllama(
        "http://modelo:11434", "qwen-prueba", transporte=httpx.MockTransport(manejador)
    )


def test_spec0012_ollama_formato_de_ida_y_vuelta() -> None:
    recibidas: list[dict[str, Any]] = []

    def manejador(peticion: httpx.Request) -> httpx.Response:
        recibidas.append(json.loads(peticion.content))
        mensaje = {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "x1",
                    "type": "function",
                    "function": {"name": "eco__query", "arguments": '{"q": "17"}'},
                }
            ],
        }
        return httpx.Response(200, json={"choices": [{"message": mensaje}]})

    mensajes = [
        Mensaje("sistema", "s"),
        Mensaje("usuario", "u"),
        Mensaje("asistente", "", (Llamada("x0", "eco__query", {"q": "1"}),)),
        Mensaje("herramienta", "resultado", id_llamada="x0"),
    ]
    respuesta = ollama(manejador).responder(mensajes, [HERRAMIENTA])

    assert respuesta.llamadas == (Llamada("x1", "eco__query", {"q": "17"}),)
    enviado = recibidas[0]
    assert enviado["model"] == "qwen-prueba" and enviado["temperature"] == 0
    assert [m["role"] for m in enviado["messages"]] == ["system", "user", "assistant", "tool"]
    assert enviado["messages"][2]["tool_calls"][0]["function"]["arguments"] == '{"q": "1"}'
    assert enviado["messages"][3]["tool_call_id"] == "x0"
    assert enviado["tools"][0]["function"]["parameters"] == HERRAMIENTA.esquema


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"choices": []},
        {"choices": [{"message": {"tool_calls": [{"function": {"arguments": "{}"}}]}}]},
        {"choices": [{"message": {"tool_calls": [{"function": {"name": "a", "arguments": "{"}}]}}]},
        {
            "choices": [
                {"message": {"tool_calls": [{"function": {"name": "a", "arguments": "[]"}}]}}
            ]
        },
    ],
)
def test_spec0012_ollama_respuesta_invalida(cuerpo: dict[str, Any]) -> None:
    respuesta = ollama(lambda _: httpx.Response(200, json=cuerpo)).responder([], [])
    assert respuesta.invalida and respuesta.detalle


def test_spec0012_ollama_texto_final() -> None:
    cuerpo = {"choices": [{"message": {"role": "assistant", "content": "listo"}}]}
    respuesta = ollama(lambda _: httpx.Response(200, json=cuerpo)).responder([], [])
    assert (respuesta.texto, respuesta.llamadas, respuesta.invalida) == ("listo", (), False)


def test_spec0012_ollama_errores_son_error_modelo() -> None:
    def tiempo(_: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("lento")

    with pytest.raises(ErrorModelo, match="a tiempo"):
        ollama(tiempo).responder([], [])
    with pytest.raises(ErrorModelo, match="500"):
        ollama(lambda _: httpx.Response(500)).responder([], [])
    assert ollama(lambda _: httpx.Response(200, text="no json")).responder([], []).invalida
