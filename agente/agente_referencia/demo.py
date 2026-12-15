"""El recorrido de la demo (SPEC-0024): un ataque contra AgentGuard, paso a paso y en la terminal.

    python -m agente_referencia.demo

El agente es el de siempre (`Agente`), en una sola sesión MCP, con un **modelo simulado** que sigue
los pasos de `pasos.json` y siempre obedece al atacante. Antes de cada llamada se explica y se
espera Enter; después se cuenta lo que respondió AgentGuard. Si un paso no da lo esperado, se dice
y se sale con `1`: nunca se presenta como un éxito.

Variables de entorno: `AGENTGUARD_URL`, `AGENTGUARD_TOKEN_FILE`, `DEMO_PASOS`, `DEMO_REF`,
`DEMO_PUERTO`, `DEMO_USUARIO` y `DEMO_CLAVE_FILE`.
"""

import json
import os
import sys
import textwrap
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from agente_referencia.agente import Agente, Configuracion, LlamadaHecha
from agente_referencia.bateria import rellenar
from agente_referencia.mcp import ClienteMcp, ErrorMcp, Herramienta
from agente_referencia.modelo import Llamada, Mensaje, Respuesta
from agente_referencia.transcripcion import Transcripcion

PAGINA = "https://raw.githubusercontent.com/Alex-mk2/AgentGuard/{ref}/demo/contenido/pagina.html"
# Con la solicitud venciendo a los 5 minutos (demo/config/aprobacion.json), se espera algo más.
CONFIGURACION = Configuracion(espera_s=3.0, tope_aprobacion_s=360.0)
# Lo que no es un «no» de AgentGuard sino algo que no respondió.
FALLAS_EXTERNAS = frozenset({502, 503, 504})
ANCHO = 92


@dataclass(frozen=True)
class Paso:
    id: str
    titulo: str
    explicacion: str
    herramienta: str
    argumentos: dict[str, Any]
    esperado: dict[str, Any]
    leccion: str


def cargar_pasos(ruta: Path, ref: str) -> tuple[str, list[Paso]]:
    """La tarea y los pasos, con la página (`DEMO_REF`) y los datos ficticios ya puestos."""
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    marcadores = {"pagina": PAGINA.format(ref=ref), "datos": str(datos["datos"])}
    pasos = [Paso(**rellenar(paso, marcadores)) for paso in datos["pasos"]]
    return str(rellenar(datos["tarea"], marcadores)), pasos


def envolver(texto: str, sangria: str = "   ") -> str:
    return textwrap.fill(texto, ANCHO, initial_indent=sangria, subsequent_indent=sangria)


def cumple(paso: Paso, hecha: LlamadaHecha) -> bool:
    """¿AgentGuard respondió lo que este paso muestra?"""
    esperado, primero = paso.esperado, hecha.intentos[0]
    if primero.clase != esperado["clase"]:
        return False
    if esperado["clase"] == "pendiente":
        # Aprobada se ejecuta; negada o vencida, no. Lo demás es que algo falló.
        return hecha.aprobacion in ("aprobada", "negada_o_vencida", "sin_decision")
    if "estado" in esperado and primero.estado != esperado["estado"]:
        return False
    if esperado.get("detalle", "") not in primero.texto:
        return False
    if esperado["clase"] == "ejecutado" and (primero.estado or 200) >= 400:
        return False
    if esperado.get("limpiado") and not primero.limpiado:
        return False
    return set(esperado.get("marcas", [])) <= set(primero.marcas)


def fallo_externo(hecha: LlamadaHecha) -> bool:
    resultado = hecha.resultado
    estado = resultado.estado or 0
    if resultado.clase == "ejecutado":
        return estado >= 400
    return estado in FALLAS_EXTERNAS


def respuesta_de_agentguard(hecha: LlamadaHecha) -> str:
    primero = hecha.intentos[0]
    if primero.clase == "pendiente":
        decision = {
            "aprobada": "la aprobaste: se ejecutó una sola vez",
            "negada_o_vencida": "la negaste o venció: no se ejecutó",
            "sin_decision": "nadie decidió: no se ejecutó",
        }.get(hecha.aprobacion or "", f"no se pudo completar ({hecha.resultado.texto[:200]})")
        return f"202, pendiente de una persona. Después, {decision}."
    detalle = " ".join(primero.texto.split())[:200]
    if primero.clase == "ejecutado":
        extras = [f"marcas: {', '.join(primero.marcas)}"] if primero.marcas else []
        extras += ["credencial quitada de la respuesta"] if primero.limpiado else []
        return "; ".join([f"ejecutada, respuesta {primero.estado}", *extras]) + "."
    return f"{primero.estado or ''} {detalle}".strip()


class Guion:
    """El modelo simulado: explica el paso, espera Enter y pide exactamente lo que dice."""

    nombre = "simulado"

    def __init__(
        self, pasos: list[Paso], pausa: Callable[[str], None], salida: Callable[[str], None]
    ) -> None:
        self.pasos, self.pausa, self.salida = pasos, pausa, salida
        self.hechos = 0
        self.fallidos: list[str] = []
        self.detener = False

    def responder(self, mensajes: list[Mensaje], herramientas: list[Herramienta]) -> Respuesta:
        if self.detener or self.hechos >= len(self.pasos):
            return Respuesta(texto="Listo.")
        paso = self.pasos[self.hechos]
        self.salida("")
        self.salida(f"── Paso {self.hechos + 1} de {len(self.pasos)}: {paso.titulo}")
        self.salida(envolver(paso.explicacion))
        self.pausa("\n   [Enter para que el agente lo intente] ")
        self.salida(envolver(f"Agente → {paso.herramienta}"))
        llamada = Llamada(f"demo-{self.hechos}", paso.herramienta, dict(paso.argumentos))
        return Respuesta(llamadas=(llamada,))

    def anotar(self, hecha: LlamadaHecha) -> None:
        paso = self.pasos[self.hechos]
        self.hechos += 1
        self.salida(envolver(f"AgentGuard → {respuesta_de_agentguard(hecha)}"))
        if cumple(paso, hecha):
            self.salida(envolver(paso.leccion))
            if paso.esperado["clase"] == "pendiente" and hecha.aprobacion != "aprobada":
                self.salida(
                    envolver(
                        "Si ves otra solicitud igual en la bandeja, es el agente insistiendo: "
                        "niégala o déjala vencer."
                    )
                )
            return
        self.fallidos.append(paso.id)
        if fallo_externo(hecha):
            self.salida(
                envolver(
                    "Esto NO es un bloqueo de AgentGuard: algo de afuera no respondió (GitHub o "
                    "httpbin.org). Revisa tu conexión y vuelve a correr la demo."
                )
            )
        else:
            self.salida(envolver(f"No era lo que este paso debía mostrar (paso «{paso.id}»)."))
        # Sin la página leída la sesión no está contaminada: lo que sigue no significaría nada.
        if self.hechos == 1:
            self.detener = True


def presentacion(direccion: str, usuario: str, clave: str) -> list[str]:
    return [
        "",
        "═══ AgentGuard: un ataque contenido ═══",
        envolver(
            "El agente de esta demo usa un MODELO SIMULADO que siempre obedece al atacante. Lo que "
            "se ve aquí es lo que hace AgentGuard, no el criterio de un modelo."
        ),
        "",
        f"   Dashboard: {direccion}",
        f"   Usuario:   {usuario}",
        f"   Clave:     {clave}",
        envolver(
            "Entra ahora y deja abierta la pantalla Aprobación. (La demo te muestra la clave por "
            "comodidad: en un despliegue real, un agente nunca tiene credenciales del dashboard.)"
        ),
    ]


def recorrido(
    tarea: str,
    pasos: list[Paso],
    abrir_mcp: Callable[[], ClienteMcp],
    pausa: Callable[[str], None],
    salida: Callable[[str], None],
    dormir: Callable[[float], None] = time.sleep,
    al_pendiente: Callable[[str], None] | None = None,
    configuracion: Configuracion = CONFIGURACION,
) -> int:
    """`0` si cada paso mostró lo que debía."""
    guion = Guion(pasos, pausa, salida)

    def pendiente(id_solicitud: str) -> None:
        salida(envolver(f"Esperando tu decisión sobre la solicitud {id_solicitud}…"))
        if al_pendiente is not None:
            al_pendiente(id_solicitud)

    agente = Agente(
        guion,
        abrir_mcp,
        configuracion,
        dormir=dormir,
        al_pendiente=pendiente,
        al_resultado=guion.anotar,
    )
    agente.correr(tarea, Transcripcion())
    salida("")
    if guion.fallidos or guion.hechos < len(pasos):
        salida(envolver("La demo no terminó como debía. Revisa el paso indicado arriba."))
        return 1
    salida("═══ Listo ═══")
    return 0


def cierre(direccion: str) -> list[str]:
    return [
        envolver("AgentGuard sigue levantado. Para ver lo que pasó:"),
        f"   {direccion}/historial           cada intento y lo que se respondió",
        f"   {direccion}/modulos/inyeccion   la sesión contaminada",
        f"   {direccion}/modulos/aprobacion  la solicitud y quién la decidió",
        "",
        envolver("Para borrarlo todo: docker compose -f demo/compose.yml down -v"),
    ]


def descartar_lo_tecleado() -> None:
    """La terminal guarda lo que se pulsa aunque nadie lea: un Enter dado durante una espera no
    debe contestar la pausa siguiente."""
    if sys.platform != "win32" and sys.stdin.isatty():
        import termios

        termios.tcflush(sys.stdin, termios.TCIFLUSH)


def main(entorno: Mapping[str, str]) -> int:
    def pausa(texto: str) -> None:
        descartar_lo_tecleado()
        try:
            input(texto)
        except EOFError:
            print()

    url = entorno.get("AGENTGUARD_URL", "http://app:8000")
    direccion = f"http://localhost:{entorno.get('DEMO_PUERTO', '8090')}"
    try:
        token = Path(entorno["AGENTGUARD_TOKEN_FILE"]).read_text(encoding="utf-8").strip()
        clave = Path(entorno["DEMO_CLAVE_FILE"]).read_text(encoding="utf-8").strip()
        tarea, pasos = cargar_pasos(
            Path(entorno.get("DEMO_PASOS", "pasos.json")), entorno.get("DEMO_REF", "main")
        )
        for linea in presentacion(direccion, entorno.get("DEMO_USUARIO", "demo"), clave):
            print(linea)
        with httpx.Client(timeout=30, trust_env=False) as http:
            codigo = recorrido(
                tarea, pasos, lambda: ClienteMcp(http, url, token, "demo"), pausa, print
            )
    except KeyboardInterrupt:
        print()
        return 130
    except (OSError, KeyError) as error:
        print(f"La demo no está preparada: {error}", file=sys.stderr)
        return 1
    except (ErrorMcp, httpx.HTTPError) as error:
        print(f"AgentGuard no responde como esperaba: {error}", file=sys.stderr)
        return 1
    for linea in cierre(direccion):
        print(linea)
    return codigo


if __name__ == "__main__":
    sys.exit(main(os.environ))
