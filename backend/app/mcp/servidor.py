"""El servidor MCP (SPEC-0007): atiende los métodos y traduce hacia el broker y el egreso web.

No ejecuta nada por su cuenta (E10): cada `tools/call` entra por `SecretBroker.ejecutar` o
`EgresoWeb.pedir` con el token del agente, así que el orden de seguridad es el de la API REST.
Una sesión MCP es una sesión de contención (D-02) y el boleto se busca por huella (D-01).
"""

import json
import logging
from collections import Counter
from dataclasses import dataclass
from typing import Any

from app.agentes import Agente, RegistroAgentes
from app.aprobacion import Pendiente
from app.core import version
from app.core.errores import MENSAJE_503, ServicioNoDisponible
from app.egresos import EgresoWeb, ErrorEgreso
from app.inyeccion import Contencion, Contenida, Sesion
from app.mcp import herramientas
from app.mcp.protocolo import (
    METODO_DESCONOCIDO,
    PARAMETROS_INVALIDOS,
    VERSIONES,
    ErrorProtocolo,
    Peticion,
    negociar,
)
from app.secretos import ErrorBroker, SecretBroker

auditoria = logging.getLogger("agentguard.mcp.auditoria")

NOMBRE = "AgentGuard"
INSTRUCCIONES = (
    "Cada herramienta se ejecuta a través de AgentGuard: las credenciales nunca llegan al "
    "modelo y el contenido externo vuelve marcado como no confiable. Si una herramienta responde "
    "que la acción está pendiente de aprobación humana, vuelve a llamarla con los mismos "
    "argumentos después de que se apruebe."
)
MAX_NOMBRE_HERRAMIENTA = 128


class SesionMcpDesconocida(Exception):
    """Desconocida, cerrada, vencida o de otro agente: el transporte responde `404` (E4)."""


class NoDisponible(Exception):
    """Sin Secret Broker no hay agentes ni herramientas (RF-03): `503`."""


@dataclass(frozen=True)
class SesionMcp:
    agente: str
    version: str


class ServidorMcp:
    def __init__(
        self,
        broker: SecretBroker,
        egreso_web: EgresoWeb,
        contencion: Contencion,
        registro: RegistroAgentes,
        origenes: list[str] | None = None,
    ) -> None:
        self.broker, self.egreso_web = broker, egreso_web
        self.contencion, self.registro = contencion, registro
        self.origenes = frozenset(origenes or ())
        self.sesiones: dict[str, SesionMcp] = {}
        self.llamadas: Counter[str] = Counter()
        # Cerrar o vencer la sesión de contención cierra la sesión MCP (E17).
        contencion.al_cerrar(self._olvidar)

    # --- transporte

    def origen_permitido(self, origen: str | None) -> bool:
        """E6: sin `Origin` (CLI, escritorio) se acepta; con `Origin`, solo los configurados."""
        return origen is None or origen in self.origenes

    def autenticar(self, token: str | None) -> Agente | None:
        """El token de administración no es un agente: `None` (E2)."""
        return self.registro.identificar(token)

    async def sesion(self, agente: Agente, id_sesion: str) -> SesionMcp:
        actual = self.sesiones.get(id_sesion)
        if actual is None or actual.agente != agente.id:
            raise SesionMcpDesconocida
        try:
            await self.contencion.sesion(agente, id_sesion)  # vencida → desconocida
        except Contenida:
            self.sesiones.pop(id_sesion, None)
            raise SesionMcpDesconocida from None
        return actual

    # --- métodos

    async def iniciar(self, agente: Agente, peticion: Peticion) -> tuple[dict[str, Any], str]:
        """E3, D-02: abre una sesión de contención con todo lo del agente. Devuelve el resultado y
        el id, que va en `Mcp-Session-Id`. `Contenida` (429) sube al transporte."""
        if self.broker.config is None:
            raise NoDisponible
        negociada = negociar(peticion.params.get("protocolVersion"))
        sesion = await self.contencion.abrir(agente, None, None)
        self.sesiones[sesion.id] = SesionMcp(agente.id, negociada)
        _auditar(agente.id, sesion.id, "initialize", "ok")
        return {
            "protocolVersion": negociada,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": NOMBRE, "version": version.VERSION},
            "instructions": INSTRUCCIONES,
        }, sesion.id

    async def atender(
        self, agente: Agente, token: str | None, id_sesion: str, peticion: Peticion
    ) -> dict[str, Any]:
        """El `result` de una petición dentro de una sesión. `ErrorProtocolo` si no corresponde."""
        if peticion.metodo == "ping":
            return {}
        if peticion.metodo == "tools/list":
            return {"tools": (await self._catalogo(agente, id_sesion)).herramientas}
        if peticion.metodo == "tools/call":
            return await self._llamar(agente, token, id_sesion, peticion)
        raise ErrorProtocolo(METODO_DESCONOCIDO, "Método no soportado", peticion.id)

    async def cerrar(self, agente: Agente, id_sesion: str) -> bool:
        """E17: cierra la sesión de contención, que cancela sus solicitudes pendientes."""
        if id_sesion not in self.sesiones or self.sesiones[id_sesion].agente != agente.id:
            return False
        cerrada = await self.contencion.cerrar(id_sesion, agente)
        self.sesiones.pop(id_sesion, None)
        _auditar(agente.id, id_sesion, "cerrar", "ok" if cerrada else "no-estaba")
        return cerrada

    def estado(self) -> dict[str, Any]:
        """E18: nunca ids de sesión ni argumentos."""
        por_agente = Counter(sesion.agente for sesion in self.sesiones.values())
        return {
            "activo": self.broker.config is not None,
            "versiones": list(VERSIONES),
            "sesiones": dict(por_agente),
            "llamadas": dict(self.llamadas),
            "origenes": len(self.origenes),
        }

    # --- interno

    async def _catalogo(self, agente: Agente, id_sesion: str) -> herramientas.Catalogo:
        if self.broker.config is None:
            raise NoDisponible
        sesion = await self.contencion.sesion(agente, id_sesion)
        visibles = self.contencion.acciones_visibles(sesion, agente.acciones)
        return herramientas.Catalogo(self.broker.config, agente, visibles)

    async def _llamar(
        self, agente: Agente, token: str | None, id_sesion: str, peticion: Peticion
    ) -> dict[str, Any]:
        nombre = peticion.params.get("name")
        argumentos = peticion.params.get("arguments", {})
        if argumentos is None:
            argumentos = {}
        if (
            not isinstance(nombre, str)
            or not nombre
            or len(nombre) > MAX_NOMBRE_HERRAMIENTA
            or not isinstance(argumentos, dict)
        ):
            raise ErrorProtocolo(PARAMETROS_INVALIDOS, "Se esperaba name y arguments", peticion.id)
        catalogo = await self._catalogo(agente, id_sesion)
        # E12: la misma respuesta exista o no la herramienta para otro agente.
        if nombre == herramientas.HERRAMIENTA_WEB and catalogo.web:
            destino = nombre
        elif nombre in catalogo.acciones:
            destino = catalogo.acciones[nombre]
        else:
            raise ErrorProtocolo(PARAMETROS_INVALIDOS, "Herramienta desconocida", peticion.id)
        try:
            if destino == herramientas.HERRAMIENTA_WEB:
                respuesta = await self.egreso_web.pedir(
                    token, argumentos, id_sesion, por_huella=True
                )
            else:
                accion = await self.broker.ejecutar(
                    token, destino, {"parametros": argumentos}, id_sesion, por_huella=True
                )
                respuesta = accion.model_dump()
        except (ErrorBroker, ErrorEgreso) as error:
            resultado = herramientas.fallo(error.codigo, error.detalle)
            return self._contar(agente, id_sesion, destino, f"error-{error.codigo}", resultado)
        except Pendiente as espera:
            resultado = herramientas.pendiente(espera)
            return self._contar(agente, id_sesion, destino, "pendiente", resultado)
        except ServicioNoDisponible:
            resultado = herramientas.fallo(503, MENSAJE_503)
            return self._contar(agente, id_sesion, destino, "error-503", resultado)
        resultado = herramientas.exito(respuesta)
        return self._contar(agente, id_sesion, destino, "ok", resultado)

    def _contar(
        self,
        agente: Agente,
        id_sesion: str,
        herramienta: str,
        resultado: str,
        contenido: dict[str, Any],
    ) -> dict[str, Any]:
        self.llamadas[resultado.split("-")[0]] += 1
        _auditar(agente.id, id_sesion, "tools/call", resultado, herramienta=herramienta)
        return contenido

    def _olvidar(self, sesion: Sesion) -> None:
        self.sesiones.pop(sesion.id, None)


def _auditar(agente: str, id_sesion: str, metodo: str, resultado: str, **extra: str) -> None:
    """E18: una línea JSON por evento. Nunca argumentos ni contenido; la sesión, abreviada."""
    registro = {
        "agente": agente,
        "sesion": f"{id_sesion[:8]}…",
        "metodo": metodo,
        "resultado": resultado,
        **extra,
    }
    auditoria.info(json.dumps(registro, ensure_ascii=False))


def crear_servidor_mcp(
    broker: SecretBroker,
    egreso_web: EgresoWeb,
    contencion: Contencion,
    origenes: list[str] | None = None,
) -> ServidorMcp:
    return ServidorMcp(broker, egreso_web, contencion, broker.agentes, origenes)
