"""El proceso principal en modo aparte (SPEC-0010 P-01, P-03, P-08): aquí no hay ningún secreto.

- `EjecutorRemoto` pide cada acción al broker y traduce sus respuestas a los mismos errores del modo
  integrado, así `SecretBroker` responde igual en los dos modos (E5). También es una `Dependencia`:
  `/health/dependencias` informa si el broker responde (E7).
- `FiltroRemoto` le pregunta al broker si un texto contiene un secreto y le pide limpiar las
  respuestas web (E13, E13b).

Si el broker no responde: `BrokerNoDisponible` o `ErrorExterno(503)`, sin su dirección (E6).

SPEC-0016: con una URL `https` el canal va con TLS mutuo. La configuración va completa o no va:
a medias, las acciones responden 503 y nunca se cae a `http`.
"""

import base64
import binascii
import logging
import time
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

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
    validar_url_broker,
)
from app.firma import EstadoVerificacion, instante
from app.pki import ArchivoTls, ConfiguracionTlsInvalida, ContextoRotativo
from app.secretos.canal import (
    PREFIJO,
    EstadoAnuncio,
    EstadoCanal,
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
# SPEC-0016: sin detalles, que podrían describir el certificado del otro lado.
ERROR_CERTIFICADO = "No se pudo verificar un certificado del canal con el broker"


class EjecutorRemoto:
    remoto = True
    nombre = "broker"

    def __init__(
        self,
        cliente: ClienteInterno | None,
        error: str | None = None,
        tls: ContextoRotativo | None = None,
    ) -> None:
        """Sin cliente (URL, token o TLS inválidos), todo responde 503 y `error` va a `/estado`.
        `tls`: el de este proceso; `None` si el canal va en claro."""
        self.cliente, self.error, self.tls = cliente, error, tls
        self.fallo_certificado = False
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
                respuesta = await canal.pedir(metodo, ruta, cuerpo)
            else:
                respuesta = await canal.pedir(metodo, ruta, cuerpo, timeout_s)
        except CanalCaido as error:
            self.fallo_certificado = error.motivo == "certificado"
            logger.warning(
                "El canal con el broker falló al verificar un certificado"
                if self.fallo_certificado
                else "El broker aparte no respondió"
            )
            raise BrokerNoDisponible() from None
        self.fallo_certificado = False
        return respuesta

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
                "canal": None,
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
                "canal": self._estado_canal(None),
            }
        return {
            "secretos": informe.secretos,
            "acciones": informe.acciones,
            "error": informe.error,
            "fuente": informe.fuente.model_dump() if informe.fuente else None,
            "aprobacion": informe.aprobacion.model_dump() if informe.aprobacion else None,
            "canal": self._estado_canal(informe.canal),
        }

    def _estado_canal(self, del_broker: EstadoCanal | None) -> EstadoCanal:
        """SPEC-0016 E8: lo del broker más lo de este proceso. Es TLS mutuo solo si los dos lo
        dicen: si algo termina el TLS en el camino, el broker sirve en claro."""
        broker = del_broker or EstadoCanal(modo="en_claro" if self.tls is None else "tls_mutuo")
        app_vence = ca_app = error = None
        if self.tls is not None:
            app_vence, ca_app = self.tls.cert_vence, self.tls.ca_vence
            error = self.tls.error
        if error is None and self.fallo_certificado:
            error = ERROR_CERTIFICADO
        cas = [vence for vence in (ca_app, broker.ca_vence) if vence is not None]
        return broker.model_copy(
            update={
                "modo": "en_claro" if self.tls is None else broker.modo,
                "app_vence": app_vence,
                "ca_vence": min(cas, default=None),
                "error": error or broker.error,
            }
        )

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
    url: str,
    entorno: Mapping[str, str],
    transporte: TransporteInterno | None = None,
    ca: str = "",
    cert: str = "",
    clave: str = "",
) -> EjecutorRemoto:
    """Con URL, token o TLS inválidos AgentGuard arranca igual, pero las acciones responden 503 y
    el motivo va al log y a `/estado` (caso borde: falla cerrado). Sin valores en el mensaje."""
    try:
        token = leer_token(entorno)
        url = validar_url_broker(url)
        tls = _tls_de_app(url, ca, cert, clave)
        cliente = ClienteInterno(
            url, token, transporte, contexto=None if tls is None else tls.contexto
        )
        return EjecutorRemoto(cliente, tls=tls)
    except (TokenServicioInvalido, UrlInvalida, ConfiguracionTlsInvalida) as error:
        logger.error("Broker aparte sin configurar: %s", error)
        return EjecutorRemoto(None, str(error))


def _tls_de_app(url: str, ca: str, cert: str, clave: str) -> ContextoRotativo | None:
    """SPEC-0016 P-06: `https` exige las tres rutas; con `http` no va ninguna (sería creer que el
    canal está cifrado cuando no lo está)."""
    rutas = {
        "SECRETOS_BROKER_CA": ca,
        "SECRETOS_BROKER_CERT": cert,
        "SECRETOS_BROKER_CLAVE": clave,
    }
    if urlsplit(url).scheme == "http":
        sobran = [variable for variable, ruta in rutas.items() if ruta]
        if sobran:
            raise ConfiguracionTlsInvalida(
                f"{', '.join(sobran)} con SECRETOS_BROKER_URL en http: usa https o quítalas"
            )
        return None
    faltan = [variable for variable, ruta in rutas.items() if not ruta]
    if faltan:
        raise ConfiguracionTlsInvalida(f"SECRETOS_BROKER_URL en https: falta {', '.join(faltan)}")
    archivos = {variable: ArchivoTls(variable, Path(ruta)) for variable, ruta in rutas.items()}
    return ContextoRotativo(
        "cliente",
        archivos["SECRETOS_BROKER_CERT"],
        archivos["SECRETOS_BROKER_CLAVE"],
        archivos["SECRETOS_BROKER_CA"],
    )
