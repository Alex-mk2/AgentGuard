"""El broker aparte (SPEC-0010): ejecuta acciones con su credencial y nada más.

Corre en su propio contenedor con `python -m app.broker`, sin base, sin frontend y sin rutas para
agentes ni personas. Trata al proceso principal como no confiable (H3):
- recibe solo el id de la acción, los parámetros y el agente (para la auditoría);
- vuelve a validar todo con **su** `SECRETOS_CONFIG` y sale por **su** `Salida` (allowlist, DLP con
  sus variantes, IP públicas), así el proceso principal no puede dirigir una credencial a otro host;
- exige el token de servicio y aplica un límite global por minuto;
- ninguna respuesta trae el valor de un secreto (E3).

SPEC-0011: los secretos salen del entorno (`SECRETOS_FUENTE=entorno`, por defecto) o de un gestor
externo (`vault`: Vault u OpenBao, con `SECRETOS_VAULT_CONFIG`). Hay una sola fuente por broker, y
con el gestor una configuración inválida deja al broker sin secretos: nunca cae al entorno.

SPEC-0014: con `APROBADORES_CONFIG`, toda acción `aprobacion: siempre` de **su** configuración
exige la firma WebAuthn de un aprobador que él conoce, sobre la huella que él mismo calcula con los
valores validados. Así un proceso principal comprometido no la ejecuta sin una persona. Sin el
archivo, todo sigue como antes y se avisa; con uno inválido, toda `siempre` se niega.

SPEC-0015: la firma ya no pasa por el principal. Él **anuncia** la solicitud (`/anuncios`), la
persona la firma en la página del broker (`app.broker.pagina`, en su propio puerto) y al ejecutar
el principal manda solo el id: el broker consume el anuncio firmado. `crear_app_broker` devuelve el
despacho que reparte cada socket a su app (P-01).

SPEC-0016: con `BROKER_TLS_*` el canal va con TLS mutuo (sin certificado de cliente no se llega ni
a pedir el token) y con `FIRMA_TLS_*` la página va con HTTPS. La configuración va completa o el
broker no arranca.

Los errores llevan `codigo`, para que el proceso principal responda lo mismo que en modo integrado
(E5), y nunca el valor recibido.
"""

import asyncio
import base64
import binascii
import json
import logging
import os
import ssl
import time
from collections.abc import AsyncIterator, Mapping, MutableMapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import Body, Depends, FastAPI, Header
from fastapi import Path as Ruta
from fastapi.responses import JSONResponse
from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.arranque import Escucha
from app.broker.despacho import Despacho
from app.broker.limite import Limite
from app.broker.pagina import crear_app_pagina
from app.core import version
from app.core.config import RAIZ_REPO
from app.core.errores import registrar_manejadores
from app.core.registro import configurar_logging
from app.core.tope import TopePeticion
from app.egresos import (
    Bloqueado,
    ErrorExterno,
    Resolutor,
    Transporte,
    TransporteInterno,
    UrlInvalida,
    crear_salida,
    limpiar,
)
from app.firma import (
    PATRON_SOLICITUD,
    AnuncioRechazado,
    Anuncios,
    ConfiguracionAprobadoresInvalida,
    FirmaInvalida,
    Registro,
    Verificador,
    cargar,
    huella,
)
from app.pki import ArchivoTls, ConfiguracionTlsInvalida, ContextoRotativo
from app.secretos import (
    PREFIJO_CANAL,
    ConfiguracionBroker,
    ConfiguracionBrokerInvalida,
    ConfiguracionVaultInvalida,
    DestinoAlterado,
    EjecutorLocal,
    EstadoAnuncio,
    EstadoCanal,
    FuenteEntorno,
    FuenteSinGestor,
    FuenteVault,
    InformeBroker,
    ParametrosInvalidos,
    PedidoAccion,
    PedidoAnuncio,
    PedidoContiene,
    PedidoLimpiar,
    RespuestaEjecucion,
    RespuestaLimpieza,
    SinSecreto,
    TokenServicioInvalido,
    cargar_validada,
    cargar_vault,
    leer_credenciales,
    leer_token,
    token_coincide,
    validar_parametros,
)

logger = logging.getLogger("agentguard.broker")
auditoria = logging.getLogger("agentguard.broker.auditoria")

PUERTO = 8001
PUERTO_FIRMA = 8002  # SPEC-0015 P-01: la página de firma, en su propio socket
PUERTO_SALUD = 8003  # SPEC-0016 P-05: solo en 127.0.0.1, con TLS mutuo en el canal
# El cuerpo a limpiar llega en base64 dentro de JSON (P-04).
MAX_BYTES_PETICION = 2 * 1_048_576
# `/filtrar` lo dispara cada egreso web: cupo aparte y más amplio que el de las acciones (P-06).
FACTOR_FILTRO = 10
# Más de esto, la búsqueda corre en un hilo (como el DLP de la salida).
EN_HILO_DESDE = 65_536


class ConfigBroker(BaseSettings):
    """Solo variables de entorno: la imagen no trae `.env`. Sin `DATABASE_URL`: no usa la base."""

    model_config = SettingsConfigDict(extra="ignore")

    secretos_config: Path | None = None
    egresos_config: Path | None = None
    secretos_http_local: bool = False
    secretos_fuente: Literal["entorno", "vault"] = "entorno"
    secretos_vault_config: Path | None = None
    aprobadores_config: Path | None = None  # SPEC-0014
    # SPEC-0015 P-01: los mismos puertos que abre el arranque (`PORT`, `FIRMA_PUERTO`); el
    # despacho reparte por el socket que recibió cada conexión.
    port: int = Field(default=PUERTO, ge=1, le=65535)
    firma_puerto: int = Field(default=PUERTO_FIRMA, ge=1, le=65535)
    firma_dist: Path = RAIZ_REPO / "frontend" / "dist-firma"  # el build de la página (P-10)
    # SPEC-0016: rutas a archivos PEM; vacías = sin TLS.
    broker_tls_cert: str = ""
    broker_tls_clave: str = ""
    broker_tls_ca_clientes: str = ""
    firma_tls_cert: str = ""
    firma_tls_clave: str = ""
    salud_puerto: int = Field(default=PUERTO_SALUD, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


def _error(
    estado: int, codigo: str, detalle: Any, cabeceras: dict[str, str] | None = None, **extra: Any
) -> JSONResponse:
    return JSONResponse(
        status_code=estado,
        content={"detail": detalle, "codigo": codigo, **extra},
        headers=cabeceras,
    )


def _invalido() -> JSONResponse:
    # Sin el valor recibido (RF-04): solo que la forma no es la esperada.
    return _error(422, "forma", [{"loc": ["body"], "msg": "Forma inválida", "type": "forma"}])


def crear_app_broker(
    config: ConfigBroker | None = None,
    entorno: Mapping[str, str] | MutableMapping[str, str] | None = None,
    transporte_saliente: Transporte | None = None,
    resolutor: Resolutor | None = None,
    transporte_vault: TransporteInterno | None = None,
) -> Despacho:
    """Sin argumentos, lo real (lo llama uvicorn). Sin token válido no arranca: falla cerrado.
    Devuelve el despacho; `.canal` y `.pagina` son las dos apps (para las pruebas)."""
    config = config or ConfigBroker()
    configurar_logging(config.log_level)
    if config.port == config.firma_puerto:
        logger.error("El broker no arranca: PORT y FIRMA_PUERTO deben ser distintos")
        raise SystemExit("El broker no arranca: PORT y FIRMA_PUERTO deben ser distintos")
    try:
        canal_tls, pagina_tls = _tls_canal(config), _tls_pagina(config)
    except ConfiguracionTlsInvalida as error:
        logger.error("El broker no arranca: %s", error)
        raise SystemExit(f"El broker no arranca: {error}") from None
    if canal_tls is None:
        logger.warning("El canal con el proceso principal va sin TLS (BROKER_TLS_* sin definir)")
    elif config.salud_puerto in (config.port, config.firma_puerto):
        logger.error("El broker no arranca: SALUD_PUERTO debe ser distinto")
        raise SystemExit("El broker no arranca: SALUD_PUERTO debe ser distinto")
    entorno = os.environ if entorno is None else entorno
    try:
        token = leer_token(entorno)
    except TokenServicioInvalido as error:
        logger.error("El broker no arranca: %s", error)
        raise SystemExit(f"El broker no arranca: {error}") from None

    salida = crear_salida(
        config.egresos_config, resolutor, transporte_saliente, config.secretos_http_local, entorno
    )
    acciones: ConfiguracionBroker | None = None
    error_config: str | None = None
    if config.secretos_config is None:
        error_config = "SECRETOS_CONFIG no está definido"
    else:
        try:
            acciones = cargar_validada(config.secretos_config, config.secretos_http_local)
        except ConfiguracionBrokerInvalida as error:
            error_config = str(error)
    if error_config is not None:
        logger.error("Broker sin acciones: %s", error_config)
    fuente = _crear_fuente(config, entorno, acciones, transporte_vault)
    verificador = _crear_verificador(config.aprobadores_config)
    anuncios, registro = Anuncios(verificador), Registro(verificador)
    ejecutor = EjecutorLocal(fuente, salida)
    por_minuto = acciones.broker.max_por_minuto if acciones else 1
    limite = Limite(por_minuto)
    limite_filtro = Limite(por_minuto * FACTOR_FILTRO)

    @asynccontextmanager
    async def ciclo_de_vida(_: FastAPI) -> AsyncIterator[None]:
        if not isinstance(fuente, FuenteEntorno):
            await fuente.iniciar()  # SPEC-0011 E7: login y lectura de todos
        await ejecutor.preparar()  # E14: variantes en el DLP de su salida antes de la primera
        try:
            yield
        finally:
            if not isinstance(fuente, FuenteEntorno):
                await fuente.cerrar()
            await salida.cerrar()

    app = FastAPI(
        title="AgentGuard broker",
        version=version.VERSION,
        lifespan=ciclo_de_vida,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    registrar_manejadores(app)
    app.add_middleware(TopePeticion, maximo=MAX_BYTES_PETICION)
    app.state.fuente_secretos = fuente  # para las pruebas de rotación (SPEC-0011)
    app.state.verificador = verificador  # para las pruebas de SPEC-0014
    app.state.anuncios = anuncios  # y las de SPEC-0015

    async def autorizado(authorization: Annotated[str | None, Header()] = None) -> None:
        if not token_coincide(token, authorization):
            raise _NoAutorizado()

    app.add_exception_handler(
        _NoAutorizado, lambda *_: _error(401, "token", "Token de servicio inválido")
    )
    con_token = [Depends(autorizado)]

    @app.get("/api/v1/health")
    async def health() -> dict[str, str]:
        """Sin token: lo usa el healthcheck de la imagen (E7). No dice nada de los secretos."""
        return {"estado": "ok"}

    @app.post(f"{PREFIJO_CANAL}/acciones/{{id_accion}}", dependencies=con_token)
    async def ejecutar(
        id_accion: Annotated[str, Ruta(max_length=128)],
        cuerpo: Annotated[Any, Body()] = None,
    ) -> JSONResponse:
        try:
            pedido = PedidoAccion.model_validate(cuerpo)
        except ValidationError:
            return _invalido()
        if acciones is None:
            return _error(503, "sin_config", "El broker no tiene acciones configuradas")
        espera = limite.permitir()
        if espera is not None:
            _auditar(pedido.agente, id_accion[:64], "429")
            return _error(
                429, "limite", "Límite del broker por minuto", {"Retry-After": str(espera)}
            )
        accion = acciones.accion(id_accion)
        if accion is None:
            _auditar(pedido.agente, id_accion[:64], "404")
            return _error(404, "desconocida", "Acción desconocida")
        try:
            valores = validar_parametros(accion, pedido.parametros)
        except ParametrosInvalidos as error:
            _auditar(pedido.agente, accion.id, "422")
            return _error(422, "parametros", error.errores)
        # SPEC-0014 P-08: después de validar (la huella lleva los valores) y antes de ejecutar (una
        # `siempre` sin firma no revela si su secreto está cargado). SPEC-0015 E8: la firma es la
        # que el broker guardó al firmar en su página; del principal llega solo el id.
        aprobador: str | None = None
        if accion.aprobacion == "siempre" and verificador.activo:
            datos = {"accion": accion.id, "metodo": accion.metodo, "valores": dict(valores)}
            try:
                aprobador = anuncios.consumir(pedido.solicitud, pedido.agente, huella(datos))
            except FirmaInvalida as error:
                _auditar(
                    pedido.agente,
                    accion.id,
                    f"403-aprobacion-{error.motivo}",
                    nivel=logging.WARNING,
                )
                return _error(
                    403,
                    "aprobacion",
                    "Aprobación no verificada por el broker",
                    motivo=error.motivo,
                )
        inicio = time.perf_counter()
        try:
            resultado = await ejecutor.ejecutar(accion, valores, pedido.agente)
        except SinSecreto:
            _auditar(pedido.agente, accion.id, "503")
            return _error(503, "sin_secreto", "La acción no está disponible: falta su secreto")
        except DestinoAlterado:
            _auditar(pedido.agente, accion.id, "destino-alterado", inicio, logging.ERROR)
            return _error(502, "destino_alterado", "La petición no coincide con el destino")
        except Bloqueado as error:
            _auditar(pedido.agente, accion.id, f"403-{error.resultado}", inicio, logging.WARNING)
            return _error(
                403,
                "bloqueado",
                error.detalle,
                resultado=error.resultado,
                reglas=list(error.reglas),
            )
        except ErrorExterno as error:
            _auditar(pedido.agente, accion.id, str(error.codigo), inicio)
            return _error(error.codigo, "externo", error.motivo)
        _auditar(
            pedido.agente,
            accion.id,
            str(resultado.estado),
            inicio,
            logging.WARNING if resultado.limpiado else logging.INFO,
            aprobador=aprobador,
        )
        return JSONResponse(
            RespuestaEjecucion(
                estado=resultado.estado,
                cabeceras=resultado.cabeceras,
                cuerpo_base64=base64.b64encode(resultado.cuerpo).decode("ascii"),
                limpiado=resultado.limpiado,
            ).model_dump()
        )

    @app.post(f"{PREFIJO_CANAL}/anuncios/{{id_accion}}", dependencies=con_token)
    async def anunciar(
        id_accion: Annotated[str, Ruta(max_length=128)],
        cuerpo: Annotated[Any, Body()] = None,
    ) -> JSONResponse:
        """SPEC-0015 E1, P-03: el broker valida con **su** configuración lo que se va a mostrar y
        firmar. Sin el límite de acciones: anunciar no usa ninguna credencial, y los topes de
        `Anuncios` acotan la memoria."""
        try:
            pedido = PedidoAnuncio.model_validate(cuerpo)
        except ValidationError:
            return _invalido()
        if acciones is None:
            return _error(503, "sin_config", "El broker no tiene acciones configuradas")
        accion = acciones.accion(id_accion)
        if accion is None:
            _auditar(pedido.agente, id_accion[:64], "anuncio-404", nivel=logging.WARNING)
            return _error(404, "desconocida", "Acción desconocida")
        if accion.aprobacion != "siempre":
            _auditar(pedido.agente, accion.id, "anuncio-422-no-siempre", nivel=logging.WARNING)
            return _error(422, "no_siempre", "La acción no pide firma: no se anuncia")
        try:
            valores = validar_parametros(accion, pedido.parametros)
        except ParametrosInvalidos as error:
            _auditar(pedido.agente, accion.id, "anuncio-422", nivel=logging.WARNING)
            return _error(422, "parametros", error.errores)
        try:
            nuevo = anuncios.anunciar(
                pedido.solicitud,
                pedido.agente,
                accion.id,
                accion.metodo,
                valores,
                pedido.vence,
                host=urlsplit(accion.url).hostname or "",
                descripcion=accion.descripcion,
            )
        except AnuncioRechazado as error:
            _auditar(pedido.agente, accion.id, f"anuncio-{error.motivo}", nivel=logging.WARNING)
            return _rechazo_anuncio(error)
        if nuevo:
            _auditar(pedido.agente, accion.id, "anuncio")
        return JSONResponse({"nuevo": nuevo}, status_code=201 if nuevo else 200)

    @app.get(f"{PREFIJO_CANAL}/anuncios/{{solicitud}}", dependencies=con_token)
    async def anuncio(solicitud: Annotated[str, Ruta(pattern=PATRON_SOLICITUD)]) -> JSONResponse:
        """SPEC-0015 E6: el principal pregunta antes de aprobar. Solo quién firmó."""
        conocida, firmante = anuncios.firmante(solicitud)
        return JSONResponse(EstadoAnuncio(conocida=conocida, firmante=firmante).model_dump())

    @app.post(f"{PREFIJO_CANAL}/filtrar", dependencies=con_token)
    async def filtrar(cuerpo: Annotated[Any, Body()] = None) -> JSONResponse:
        """E13 y E13b. Solo variantes completas de un secreto calzan: una búsqueda por partes no
        revela prefijos."""
        operacion = cuerpo.get("operacion") if isinstance(cuerpo, dict) else None
        try:
            pedido = (
                PedidoContiene.model_validate(cuerpo)
                if operacion == "contiene"
                else PedidoLimpiar.model_validate(cuerpo)
            )
        except ValidationError:
            return _invalido()
        espera = limite_filtro.permitir()
        if espera is not None:
            return _error(
                429, "limite", "Límite del broker por minuto", {"Retry-After": str(espera)}
            )
        formas = await ejecutor.formas()
        if isinstance(pedido, PedidoContiene):
            if sum(len(texto) for texto in pedido.textos) > EN_HILO_DESDE:
                hallado = await asyncio.to_thread(salida.dlp.contiene_secreto, pedido.textos)
            else:
                hallado = salida.dlp.contiene_secreto(pedido.textos)
            return JSONResponse({"contiene": hallado})
        try:
            datos = base64.b64decode(pedido.cuerpo_base64, validate=True)
        except (binascii.Error, ValueError):
            return _invalido()
        cuerpo_limpio, limpiado = limpiar(datos, formas)
        cabeceras: list[tuple[str, str]] = []
        for nombre, valor in pedido.cabeceras:
            limpio, tocado = limpiar(valor.encode("utf-8", "replace"), formas)
            limpiado |= tocado
            cabeceras.append((nombre, limpio.decode("utf-8", "replace")))
        return JSONResponse(
            RespuestaLimpieza(
                cuerpo_base64=base64.b64encode(cuerpo_limpio).decode("ascii"),
                cabeceras=cabeceras,
                limpiado=limpiado,
            ).model_dump()
        )

    @app.get(f"{PREFIJO_CANAL}/estado", dependencies=con_token)
    async def estado() -> JSONResponse:
        """Nombres de secretos cargados y de acciones; nunca valores (E3, E17)."""
        return JSONResponse(
            InformeBroker(
                canal=_estado_canal(canal_tls, pagina_tls),
                secretos=sorted(fuente.nombres()),
                acciones=[a.id for a in acciones.acciones] if acciones else [],
                max_por_minuto=limite.por_minuto,
                error=error_config,
                fuente=fuente.estado(),
                aprobacion=anuncios.estado(
                    a.id
                    for a in (acciones.acciones if acciones else [])
                    if a.aprobacion == "siempre"
                ),
            ).model_dump(mode="json")
        )

    pagina = crear_app_pagina(anuncios, registro, config.firma_dist)
    escuchas = [
        # Dentro del contenedor debe escuchar en todas las interfaces: el canal no se publica y la
        # página solo en 127.0.0.1 (compose).
        Escucha("0.0.0.0", config.port, _contexto(canal_tls)),  # nosec B104
        Escucha("0.0.0.0", config.firma_puerto, _contexto(pagina_tls)),  # nosec B104
    ]
    salud = None
    if canal_tls is not None:
        escuchas.append(Escucha("127.0.0.1", config.salud_puerto))
        salud = (config.salud_puerto, _app_salud())
    return Despacho(app, pagina, config.port, config.firma_puerto, escuchas, salud)


def _contexto(tls: ContextoRotativo | None) -> ssl.SSLContext | None:
    return None if tls is None else tls.contexto


def _estado_canal(canal: ContextoRotativo | None, pagina: ContextoRotativo | None) -> EstadoCanal:
    """SPEC-0016 E7, E8: lo vigente en este proceso y, si un archivo nuevo no sirvió, por qué."""
    for tls in (canal, pagina):
        if tls is not None:
            tls.revisar()
    return EstadoCanal(
        modo="en_claro" if canal is None else "tls_mutuo",
        broker_vence=None if canal is None else canal.cert_vence,
        ca_vence=None if canal is None else canal.ca_vence,
        pagina_https=pagina is not None,
        error=next((t.error for t in (canal, pagina) if t is not None and t.error), None),
    )


def _app_salud() -> FastAPI:
    """SPEC-0016 P-05: lo único que responde el socket local."""
    salud = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @salud.get("/api/v1/health")
    async def health() -> dict[str, str]:
        return {"estado": "ok"}

    return salud


def _completas(variables: dict[str, str]) -> dict[str, ArchivoTls] | None:
    """SPEC-0016 P-06: todas o ninguna."""
    faltan = [nombre for nombre, ruta in variables.items() if not ruta]
    if len(faltan) == len(variables):
        return None
    if faltan:
        raise ConfiguracionTlsInvalida(f"TLS a medias: falta {', '.join(faltan)}")
    return {nombre: ArchivoTls(nombre, Path(ruta)) for nombre, ruta in variables.items()}


def _tls_canal(config: ConfigBroker) -> ContextoRotativo | None:
    archivos = _completas(
        {
            "BROKER_TLS_CERT": config.broker_tls_cert,
            "BROKER_TLS_CLAVE": config.broker_tls_clave,
            "BROKER_TLS_CA_CLIENTES": config.broker_tls_ca_clientes,
        }
    )
    if archivos is None:
        return None
    return ContextoRotativo(
        "canal",
        archivos["BROKER_TLS_CERT"],
        archivos["BROKER_TLS_CLAVE"],
        archivos["BROKER_TLS_CA_CLIENTES"],
    )


def _tls_pagina(config: ConfigBroker) -> ContextoRotativo | None:
    archivos = _completas(
        {"FIRMA_TLS_CERT": config.firma_tls_cert, "FIRMA_TLS_CLAVE": config.firma_tls_clave}
    )
    if archivos is None:
        return None
    return ContextoRotativo("pagina", archivos["FIRMA_TLS_CERT"], archivos["FIRMA_TLS_CLAVE"])


def _rechazo_anuncio(error: AnuncioRechazado) -> JSONResponse:
    """Contrato de P-03. Ningún rechazo trae los datos recibidos."""
    if error.motivo == "distinto":
        return _error(409, "anuncio_distinto", "Ya hay un anuncio con ese id y otros datos")
    if error.motivo == "tope":
        return _error(429, "limite", "El broker tiene demasiados anuncios pendientes")
    if error.motivo == "vencido":
        return _error(422, "vencido", "La solicitud ya venció")
    return _error(
        403, "aprobacion", "La verificación de aprobaciones no es válida", motivo="config"
    )


def _crear_fuente(
    config: ConfigBroker,
    entorno: Mapping[str, str],
    acciones: ConfiguracionBroker | None,
    transporte: TransporteInterno | None,
) -> FuenteEntorno | FuenteVault | FuenteSinGestor:
    """P-03. Con el gestor, los `AGENTGUARD_SECRETO_*` se retiran del entorno igual (E1): se
    descartan y se avisa solo con los nombres."""
    del_entorno = FuenteEntorno(entorno)
    if config.secretos_fuente == "entorno":
        return del_entorno
    ignorados = sorted(del_entorno.nombres() | del_entorno.rechazados)
    del del_entorno
    if ignorados:
        logger.warning(
            "SECRETOS_FUENTE=vault: se ignoran los secretos del entorno (%s)", ", ".join(ignorados)
        )
    try:
        role_id, secret_id = leer_credenciales(entorno)
        if config.secretos_vault_config is None:
            raise ConfiguracionVaultInvalida("SECRETOS_VAULT_CONFIG no está definido")
        vault = cargar_vault(config.secretos_vault_config)
        declarados = frozenset(
            a.secreto for a in (acciones.acciones if acciones else []) if a.secreto is not None
        )
        fuente: FuenteVault | FuenteSinGestor = FuenteVault(
            vault, declarados, role_id, secret_id, transporte, config.secretos_http_local
        )
    except (ConfiguracionVaultInvalida, UrlInvalida) as error:
        logger.error("Broker sin secretos: %s", error)
        fuente = FuenteSinGestor(str(error))
    fuente.ignorados = ignorados
    return fuente


def _crear_verificador(ruta: Path | None) -> Verificador:
    """E4: sin archivo, apagado y con aviso; inválido, niega toda `siempre` (falla cerrado)."""
    if ruta is None:
        logger.warning(
            "Aprobación no verificada por el broker: APROBADORES_CONFIG no está definido. Las "
            "acciones `siempre` dependen solo de la aprobación del proceso principal."
        )
        return Verificador()
    try:
        aprobadores = cargar(ruta)
    except ConfiguracionAprobadoresInvalida as error:
        logger.error("Las acciones `siempre` se niegan: %s", error)
        return Verificador(error=str(error))
    logger.info(
        "Aprobación verificada por el broker: %d aprobadores, %d credenciales",
        aprobadores.cantidad,
        len(aprobadores.credenciales),
    )
    return Verificador(aprobadores)


class _NoAutorizado(Exception):
    """Sin token de servicio válido (E9): 401, antes de leer el cuerpo."""


def _auditar(
    agente: str,
    accion: str,
    resultado: str,
    inicio: float | None = None,
    nivel: int = logging.INFO,
    aprobador: str | None = None,
) -> None:
    """E12: una línea JSON por ejecución. Sin parámetros, cuerpo ni cabeceras. SPEC-0014 E13: el
    usuario que firmó, si hubo firma; nunca la firma."""
    registro: dict[str, Any] = {"agente": agente, "accion": accion, "resultado": resultado}
    if inicio is not None:
        registro["ms"] = round((time.perf_counter() - inicio) * 1000)
    if aprobador is not None:
        registro["aprobador"] = aprobador
    auditoria.log(nivel, json.dumps(registro, ensure_ascii=False))
