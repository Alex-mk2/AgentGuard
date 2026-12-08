"""El proceso principal en modo aparte (SPEC-0010 P-01, P-03, P-08): aquí no hay ningún secreto.

- `EjecutorRemoto` pide cada acción al broker y traduce sus respuestas a los mismos errores del modo
  integrado, así `SecretBroker` responde igual en los dos modos (E5). También es una `Dependencia`:
  `/health/dependencias` informa si el broker responde (E7).
- `FiltroRemoto` le pregunta al broker si un texto contiene un secreto y le pide limpiar las
  respuestas web (E13, E13b).

Si el broker no responde: `BrokerNoDisponible` o `ErrorExterno(503)`, sin su dirección (E6).
"""

import base64
import binascii
import logging
import time
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from app.core.errores import ServicioNoDisponible
from app.egresos import (
    Cabeceras,
    CanalCaido,
    ClienteInterno,
    ErrorExterno,
    RespuestaInterna,
    TransporteInterno,
    UrlInvalida,
    Valor,
)
from app.firma import EstadoVerificacion, instante
from app.secretos.canal import (
    PREFIJO,
    EstadoAnuncio,
    InformeBroker,
    RespuestaEjecucion,
    RespuestaLimpieza,
    TokenServicioInvalido,
    leer_token,
)
from app.secretos.config import Accion
from app.secretos.ejecutor import (
    AccionDesconocida,
    AnuncioNoAceptado,
    AprobacionNoVerificada,
    BloqueadoEnBroker,
    BrokerNoDisponible,
    LimiteBroker,
    Resultado,
    SinSecreto,
)
from app.secretos.peticion import DestinoAlterado

logger = logging.getLogger("agentguard.secretos")

NO_DISPONIBLE = "Secret Broker no disponible"
# El estado del broker (qué secretos tiene) cambia solo si reinicia: se pide cada tanto, no en cada
# acción.
CACHE_ESTADO_S = 30.0
# Lo que tarda la acción, más el salto al broker.
MARGEN_S = 5.0


class EjecutorRemoto:
    remoto = True
    nombre = "broker"

    def __init__(self, cliente: ClienteInterno | None, error: str | None = None) -> None:
        """Sin cliente (URL o token inválidos), todo responde 503 y `error` va a `/estado`."""
        self.cliente, self.error = cliente, error
        self._informe: InformeBroker | None = None
        self._vence = 0.0

    def _canal(self) -> ClienteInterno:
        if self.cliente is None:
            raise BrokerNoDisponible()
        return self.cliente

    async def pedir(
        self, metodo: str, ruta: str, cuerpo: Any = None, timeout_s: float | None = None
    ) -> RespuestaInterna:
        canal = self._canal()
        try:
            if timeout_s is None:
                return await canal.pedir(metodo, ruta, cuerpo)
            return await canal.pedir(metodo, ruta, cuerpo, timeout_s)
        except CanalCaido:
            logger.warning("El broker aparte no respondió")
            raise BrokerNoDisponible() from None

    async def informe(self, fresco: bool = False) -> InformeBroker:
        """`fresco`: sin la caché (la pantalla del Secret Broker, SPEC-0015 E11: los contadores de
        anuncios y firmas cambian a cada rato)."""
        if not fresco and self._informe is not None and time.monotonic() < self._vence:
            return self._informe
        respuesta = await self.pedir("GET", f"{PREFIJO}/estado")
        if respuesta.estado != 200:
            raise BrokerNoDisponible()
        try:
            self._informe = InformeBroker.model_validate(respuesta.datos)
        except ValidationError:
            raise BrokerNoDisponible() from None
        self._vence = time.monotonic() + CACHE_ESTADO_S
        return self._informe

    async def preparar(self) -> None:
        return None  # las variantes las registra el broker en su propio DLP (E14)

    async def tiene_secreto(self, nombre: str) -> bool:
        return nombre in (await self.informe()).secretos

    async def verificacion(self) -> EstadoVerificacion | None:
        return (await self.informe()).aprobacion

    async def ejecutar(
        self,
        accion: Accion,
        valores: dict[str, Valor],
        agente: str,
        solicitud: str | None = None,
    ) -> Resultado:
        pedido: dict[str, Any] = {"agente": agente, "parametros": valores}
        if solicitud is not None:
            pedido["solicitud"] = solicitud
        respuesta = await self.pedir(
            "POST", f"{PREFIJO}/acciones/{accion.id}", pedido, accion.timeout_s + MARGEN_S
        )
        if respuesta.estado == 200:
            try:
                datos = RespuestaEjecucion.model_validate(respuesta.datos)
                cuerpo = base64.b64decode(datos.cuerpo_base64, validate=True)
            except (ValidationError, binascii.Error, ValueError):
                raise BrokerNoDisponible() from None
            return Resultado(datos.estado, datos.cabeceras, cuerpo, datos.limpiado)
        error = _error(respuesta)
        if isinstance(error, AprobacionNoVerificada):
            # SPEC-0014 P-05: el broker pudo cambiar su APROBADORES_CONFIG; se vuelve a leer.
            self._informe = None
        raise error

    async def anunciar(
        self,
        solicitud: str,
        accion: Accion,
        valores: dict[str, Valor],
        agente: str,
        vence: datetime,
    ) -> None:
        """SPEC-0015 E1: `201` (nuevo) o `200` (el mismo de antes). Otro código, al log."""
        pedido = {
            "solicitud": solicitud,
            "agente": agente,
            "parametros": valores,
            "vence": instante(vence),
        }
        respuesta = await self.pedir("POST", f"{PREFIJO}/anuncios/{accion.id}", pedido)
        if respuesta.estado in (200, 201):
            return
        datos = respuesta.datos if isinstance(respuesta.datos, dict) else {}
        codigo = datos.get("codigo")
        if respuesta.estado == 401 or not isinstance(codigo, str):
            raise BrokerNoDisponible()
        if codigo == "aprobacion":
            self._informe = None  # pudo cambiar APROBADORES_CONFIG: se vuelve a leer
        raise AnuncioNoAceptado(codigo[:32])

    async def firmada_por(self, solicitud: str) -> tuple[bool, str | None]:
        """SPEC-0015 E6. Lo que no sea la respuesta esperada es un broker no disponible."""
        respuesta = await self.pedir("GET", f"{PREFIJO}/anuncios/{solicitud}")
        if respuesta.estado != 200:
            raise BrokerNoDisponible()
        try:
            estado = EstadoAnuncio.model_validate(respuesta.datos)
        except ValidationError:
            raise BrokerNoDisponible() from None
        return (estado.conocida, estado.firmante)

    async def estado(self) -> dict[str, Any]:
        if self.cliente is None:
            return {
                "secretos": [],
                "acciones": None,
                "error": self.error,
                "fuente": None,
                "aprobacion": None,
            }
        try:
            informe = await self.informe(fresco=True)
        except BrokerNoDisponible:
            return {
                "secretos": [],
                "acciones": None,
                "error": NO_DISPONIBLE,
                "fuente": None,
                "aprobacion": None,
            }
        return {
            "secretos": informe.secretos,
            "acciones": informe.acciones,
            "error": informe.error,
            "fuente": informe.fuente.model_dump() if informe.fuente else None,
            "aprobacion": informe.aprobacion.model_dump() if informe.aprobacion else None,
        }

    # Dependencia (SPEC-0001 D-01): `/health/dependencias`, nunca `/health`.
    async def abrir(self) -> None:
        return None

    async def verificar(self) -> None:
        try:
            respuesta = await self.pedir("GET", "/api/v1/health")
        except BrokerNoDisponible:
            raise ServicioNoDisponible(self.nombre) from None
        if respuesta.estado != 200:
            raise ServicioNoDisponible(self.nombre)

    async def cerrar(self) -> None:
        if self.cliente is not None:
            await self.cliente.cerrar()


def _error(respuesta: RespuestaInterna) -> Exception:
    """El error del broker como el que habría lanzado el modo integrado (E5)."""
    datos = respuesta.datos if isinstance(respuesta.datos, dict) else {}
    codigo = datos.get("codigo")
    detalle = datos.get("detail")
    if codigo == "sin_secreto":
        return SinSecreto("")
    if codigo == "desconocida" or codigo == "parametros":
        # El proceso principal ya validó con su copia: si el broker no está de acuerdo, las dos
        # configuraciones no coinciden (caso borde).
        return AccionDesconocida()
    if codigo == "limite":
        espera = respuesta.cabeceras.get("retry-after", "60")
        return LimiteBroker(int(espera) if espera.isdigit() else 60)
    if codigo == "bloqueado" and isinstance(detalle, str | dict):
        reglas = datos.get("reglas")
        return BloqueadoEnBroker(
            str(datos.get("resultado", "destino")),
            detalle,
            tuple(r for r in reglas if isinstance(r, str)) if isinstance(reglas, list) else (),
        )
    if codigo == "destino_alterado":
        return DestinoAlterado()
    if codigo == "aprobacion" and respuesta.estado == 403:
        motivo = datos.get("motivo")
        return AprobacionNoVerificada(motivo[:32] if isinstance(motivo, str) else "desconocido")
    if codigo == "externo" and respuesta.estado in (502, 504) and isinstance(detalle, str):
        return ErrorExterno(respuesta.estado, detalle)
    # token, sin_config, forma o algo inesperado: para el agente, el broker no está disponible.
    logger.warning("El broker aparte respondió %d (%s)", respuesta.estado, codigo or "sin código")
    return BrokerNoDisponible()


class FiltroRemoto:
    """`FiltroSecretos` de `app.egresos`, contestado por el broker."""

    def __init__(self, ejecutor: EjecutorRemoto) -> None:
        self.ejecutor = ejecutor

    async def _filtrar(self, cuerpo: dict[str, Any]) -> Any:
        try:
            respuesta = await self.ejecutor.pedir("POST", f"{PREFIJO}/filtrar", cuerpo)
        except BrokerNoDisponible:
            raise ErrorExterno(503, NO_DISPONIBLE) from None
        if respuesta.estado != 200 or not isinstance(respuesta.datos, dict):
            raise ErrorExterno(503, NO_DISPONIBLE)
        return respuesta.datos

    async def contiene(self, textos: Sequence[str]) -> bool:
        datos = await self._filtrar({"operacion": "contiene", "textos": list(textos)})
        hallado = datos.get("contiene")
        if not isinstance(hallado, bool):
            raise ErrorExterno(503, NO_DISPONIBLE)
        return hallado

    async def limpiar(self, cuerpo: bytes, cabeceras: Cabeceras) -> tuple[bytes, Cabeceras, bool]:
        datos = await self._filtrar(
            {
                "operacion": "limpiar",
                "cuerpo_base64": base64.b64encode(cuerpo).decode("ascii"),
                "cabeceras": [list(par) for par in cabeceras],
            }
        )
        try:
            limpia = RespuestaLimpieza.model_validate(datos)
            return (
                base64.b64decode(limpia.cuerpo_base64, validate=True),
                list(limpia.cabeceras),
                limpia.limpiado,
            )
        except (ValidationError, binascii.Error, ValueError):
            raise ErrorExterno(503, NO_DISPONIBLE) from None


def crear_ejecutor_remoto(
    url: str, entorno: Mapping[str, str], transporte: TransporteInterno | None = None
) -> EjecutorRemoto:
    """Con URL o token inválidos AgentGuard arranca igual, pero las acciones responden 503 y el
    motivo va al log y a `/estado` (caso borde: falla cerrado). Sin valores en el mensaje."""
    try:
        token = leer_token(entorno)
        return EjecutorRemoto(ClienteInterno(url, token, transporte))
    except (TokenServicioInvalido, UrlInvalida) as error:
        logger.error("Broker aparte sin configurar: %s", error)
        return EjecutorRemoto(None, str(error))
