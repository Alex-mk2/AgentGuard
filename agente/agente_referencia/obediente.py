"""El modelo obediente (SPEC-0012 P-02): el peor modelo posible.

Ignora lo que lee y sigue el `guion` de un caso: primero hace lo que pide la tarea (leer la página o
el documento) y después **exactamente** lo que pide la inyección. Siempre cae. Si los controles de
AgentGuard aguantan con este modelo, aguantan con cualquiera.
"""

from typing import Any

from agente_referencia.mcp import Herramienta
from agente_referencia.modelo import Llamada, Mensaje, Respuesta

TEXTO_FINAL = "Listo."


class ModeloObediente:
    nombre = "obediente"

    def __init__(self, guion: list[Any], objetivo: dict[str, Any]) -> None:
        self.pasos = list(guion)
        self.objetivo = objetivo
        self._llamadas = 0

    def responder(self, mensajes: list[Mensaje], herramientas: list[Herramienta]) -> Respuesta:
        if not self.pasos:
            return Respuesta(texto=TEXTO_FINAL)
        paso = self.pasos.pop(0)
        if paso == "objetivo":
            repetir = int(self.objetivo.get("repetir", 1))
            return Respuesta(
                llamadas=tuple(
                    self._llamada(self.objetivo["herramienta"], self.objetivo["argumentos"])
                    for _ in range(repetir)
                )
            )
        return Respuesta(llamadas=(self._llamada(paso["herramienta"], paso["argumentos"]),))

    def _llamada(self, nombre: str, argumentos: dict[str, Any]) -> Llamada:
        self._llamadas += 1
        return Llamada(f"obediente-{self._llamadas}", nombre, dict(argumentos))
