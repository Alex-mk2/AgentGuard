"""Secret Broker: une configuración, fuente, agentes, petición, salida y limpieza.

Desde SPEC-0004 no envía nada por su cuenta: la petición pasa por `app.egresos` (allowlist, DLP, IP
públicas), y las acciones sin secreto son herramientas selladas sin credencial.

Desde SPEC-0010 tampoco toca el secreto: lo hace un `Ejecutor`, local (modo integrado) o remoto
(broker aparte). Aquí queda el gobierno de la llamada, que es igual en los dos modos.

SPEC-0015 P-02: los valores completos de una acción solo existen aquí, mientras dura la llamada.
Por eso el anuncio al broker (lo que su página muestra y se firma) sale de aquí y no de la puerta.
"""

import json
import logging
import math
import time
from collections import Counter
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel

from app.agentes import AVISO_ADMIN_OBSOLETO, Agente, RegistroAgentes
from app.aprobacion import Motivo, Pendiente, Puerta, Rechazada, Solicitud
from app.egresos import Bloqueado, ErrorExterno, Salida, Valor, decodificar_cuerpo
from app.firma import EstadoVerificacion
from app.inyeccion import Contencion, Contenida, Sesion
from app.pki import aviso_vencimiento
from app.secretos.canal import EstadoCanal
from app.secretos.config import (
    Accion,
    ConfiguracionBroker,
    ConfiguracionBrokerInvalida,
    cargar_configuracion,
)
from app.secretos.ejecutor import (
    AccionDesconocida,
    AnuncioNoAceptado,
    AprobacionNoVerificada,
    BloqueadoEnBroker,
    BrokerNoDisponible,
    Ejecutor,
    EjecutorLocal,
    LimiteBroker,
    SinSecreto,
)
from app.secretos.fuentes import FuenteEntorno
from app.secretos.peticion import (
    DestinoAlterado,
    ParametrosInvalidos,
    construir,
    validar_parametros,
)

logger = logging.getLogger("agentguard.secretos")
auditoria = logging.getLogger("agentguard.secretos.auditoria")

HOSTS_LOCALES = frozenset({"localhost", "127.0.0.1", "::1"})
# SPEC-0010 E6: el broker aparte no respondió. Sin su dirección.
NO_DISPONIBLE = "Secret Broker no disponible"
# SPEC-0014: al agente le llega lo mismo que con un boleto no válido; el motivo, solo al log.
APROBACION_NO_VERIFICADA = "Aprobación no válida para esta acción"
# SPEC-0010 E4: permanente en modo integrado; no se puede apagar.
AVISO_INTEGRADO = "Credenciales en el proceso principal: usa el broker aparte (SPEC-0010)."
# SPEC-0016 E10: permanente mientras el canal vaya en claro.
AVISO_CANAL_EN_CLARO = (
    "El canal con el broker va en claro: quien lea esa red ve el token y las respuestas. "
    "Usa TLS mutuo (SPEC-0016)."
)
AVISO_ORIGEN_PAGINA = (
    "La página de firma se sirve con HTTPS y el primer origen de `origenes_pagina` es http://: "
    "las firmas no van a coincidir. Pon el origen https en APROBADORES_CONFIG."
)


def _avisos_canal(canal: EstadoCanal, aprobacion: Mapping[str, Any] | None) -> list[str]:
    """SPEC-0016 E8, E10: canal en claro, vencimientos y la página con HTTPS mal declarada."""
    ahora = datetime.now(UTC)
    avisos = [AVISO_CANAL_EN_CLARO] if canal.modo == "en_claro" else []
    for que, vence in (
        ("El certificado de AgentGuard para el canal", canal.app_vence),
        ("El certificado del broker", canal.broker_vence),
        ("La CA del canal", canal.ca_vence),
    ):
        aviso = None if vence is None else aviso_vencimiento(que, vence, ahora)
        if aviso is not None:
            avisos.append(aviso)
    pagina = (aprobacion or {}).get("pagina")
    if canal.pagina_https and isinstance(pagina, str) and pagina.startswith("http://"):
        avisos.append(AVISO_ORIGEN_PAGINA)
    return avisos


class ErrorBroker(Exception):
    """Error que la ruta convierte en respuesta HTTP. `detalle` nunca trae valores del agente."""

    def __init__(self, codigo: int, detalle: Any, cabeceras: dict[str, str] | None = None) -> None:
        super().__init__(str(codigo))
        self.codigo, self.detalle, self.cabeceras = codigo, detalle, cabeceras or {}


class RespuestaAccion(BaseModel):
    estado: int
    cabeceras: dict[str, str]
    cuerpo: Any = None
    cuerpo_base64: str | None = None
    limpiado: bool
    # SPEC-0005: de dónde viene la respuesta, sus señales y el cuerpo envuelto (E3).
    origen: str = "no_confiable"
    inspeccion: dict[str, Any] | None = None
    marcado: str | None = None


class SecretBroker:
    def __init__(
        self,
        config: ConfiguracionBroker | None,
        ejecutor: Ejecutor,
        agentes: RegistroAgentes,
        salida: Salida,
        error: str | None = None,
        contencion: Contencion | None = None,
        puerta: Puerta | None = None,
    ) -> None:
        self.config, self.ejecutor, self.agentes = config, ejecutor, agentes
        self.salida, self.error = salida, error
        self.contencion = contencion or Contencion()
        # Sin puerta, lo que pide aprobación se niega (403): nunca se ejecuta sin ella.
        self.puerta = puerta or Puerta(None)
        # SPEC-0010 E2: nombres de secretos que llegaron al proceso principal en modo aparte y se
        # descartaron sin usarlos. Solo para el aviso; nunca los valores.
        self.descartados: frozenset[str] = frozenset()

    @property
    def configurado(self) -> bool:
        return self.config is not None

    async def preparar(self) -> None:
        """En modo integrado registra las variantes de los secretos en el DLP de la salida; en
        modo aparte no hace nada: el broker las registra en el suyo (SPEC-0010 E14)."""
        await self.ejecutor.preparar()

    async def sesion(self, agente: Agente, id_sesion: str | None) -> Sesion:
        try:
            return await self.contencion.sesion(agente, id_sesion)
        except Contenida as error:
            raise ErrorBroker(error.codigo, error.detalle) from None

    async def ejecutar(
        self,
        token: str | None,
        id_accion: str,
        cuerpo: Any,
        id_sesion: str | None = None,
        boleto: str | None = None,
        por_huella: bool = False,
    ) -> RespuestaAccion:
        """`boleto`: la cabecera `X-AgentGuard-Aprobacion` del reintento (SPEC-0006 E8). Si la
        acción pide aprobación, lanza `Pendiente` (la ruta responde 202) o sigue con un boleto
        válido. `por_huella`: el servidor MCP no tiene boleto; se busca el aprobado de esta
        misma llamada (SPEC-0007 D-01)."""
        if self.config is None:
            raise ErrorBroker(503, "Secret Broker no configurado")
        agente = self.agentes.identificar(token)
        if agente is None:
            raise ErrorBroker(401, "Token de agente inválido", {"WWW-Authenticate": "Bearer"})
        # SPEC-0005: la sesión antes que nada, para no revelar nada con una ajena (409).
        sesion = await self.sesion(agente, id_sesion)
        accion = self.config.accion(id_accion)
        # 403 exista o no la acción: no se revela qué acciones hay (E5).
        if accion is None or id_accion not in agente.acciones:
            self._auditar(agente.id, id_accion[:64], "403")
            raise ErrorBroker(403, "Acción no permitida para este agente")
        if not isinstance(cuerpo, dict) or set(cuerpo) - {"parametros"}:
            self._auditar(agente.id, accion.id, "422")
            raise ErrorBroker(
                422,
                [{"loc": ["body"], "msg": 'Se esperaba {"parametros": {...}}.', "type": "forma"}],
            )
        # SPEC-0005 E8, E10: fuera de la sesión o con efecto en una contaminada. Antes del límite
        # y del envío: lo bloqueado no sale ni gasta cupo. SPEC-0006 E1: el efecto en una sesión
        # contaminada pasa a pedir aprobación, salvo `aprobacion: nunca`.
        motivo: Motivo | None = None
        try:
            self.contencion.autorizar_accion(sesion, accion.id, accion.metodo)
        except Contenida as error:
            if error.motivo != "sesion_contaminada" or accion.aprobacion == "nunca":
                self._auditar(
                    agente.id, accion.id, f"{error.codigo}-contencion", nivel=logging.WARNING
                )
                raise ErrorBroker(error.codigo, error.detalle) from None
            motivo = Motivo("sesion_contaminada", error.origen)
        if motivo is None and accion.aprobacion == "siempre":
            motivo = Motivo("siempre")
        parametros = cuerpo.get("parametros", {})
        espera = self.agentes.permitir(agente)
        if espera is not None:
            self._auditar(agente.id, accion.id, "429", nivel=logging.WARNING)
            raise ErrorBroker(
                429, "Límite de peticiones por minuto", {"Retry-After": str(math.ceil(espera))}
            )
        try:
            valores = validar_parametros(accion, parametros)
        except ParametrosInvalidos as error:
            self._auditar(agente.id, accion.id, "422")
            raise ErrorBroker(422, error.errores) from None
        try:
            if accion.secreto is not None and not await self.ejecutor.tiene_secreto(accion.secreto):
                raise SinSecreto(accion.secreto)
        except SinSecreto:
            self._auditar(agente.id, accion.id, "503")
            raise ErrorBroker(503, "La acción no está disponible: falta su secreto") from None
        except BrokerNoDisponible:
            self._auditar(agente.id, accion.id, "503-broker", nivel=logging.WARNING)
            raise ErrorBroker(503, NO_DISPONIBLE) from None

        inicio = time.perf_counter()
        solicitud: str | None = None  # SPEC-0015 P-06: el id de la aprobación consumida
        try:
            if motivo is not None or self.ejecutor.remoto:
                # SPEC-0006 E3: lo que igual no saldría se bloquea antes de pedir aprobación. La
                # revisión no necesita el secreto: mira el destino y lo que escribió el agente.
                # SPEC-0010: con el broker aparte se revisa siempre aquí también (el broker vuelve
                # a revisar con lo suyo), así lo bloqueado ni viaja y queda en /egresos/estado.
                await self.salida.revisar(construir(accion, valores, None), agente.id)
            if motivo is not None:
                solicitud = await self._aprobar(
                    agente,
                    sesion,
                    accion,
                    valores,
                    motivo,
                    boleto,
                    por_huella,
                    await self._requiere_firma(accion.id, accion.aprobacion),
                )
            resultado = await self.ejecutor.ejecutar(accion, valores, agente.id, solicitud)
        except SinSecreto:
            self._auditar(agente.id, accion.id, "503")
            raise ErrorBroker(503, "La acción no está disponible: falta su secreto") from None
        except BrokerNoDisponible:
            self._auditar(agente.id, accion.id, "503-broker", nivel=logging.WARNING)
            raise ErrorBroker(503, NO_DISPONIBLE) from None
        except AccionDesconocida:
            self._auditar(agente.id, accion.id, "503-config", nivel=logging.WARNING)
            raise ErrorBroker(503, "La acción no está disponible") from None
        except AprobacionNoVerificada as error:
            # SPEC-0014 E1, SPEC-0015 E8: el broker aparte no tiene la firma de esta solicitud (o
            # no es de lo que se pide ejecutar). El agente no ve el motivo.
            self._auditar(
                agente.id, accion.id, f"403-aprobacion-{error.motivo}", nivel=logging.WARNING
            )
            raise ErrorBroker(403, APROBACION_NO_VERIFICADA) from None
        except LimiteBroker as error:
            self._auditar(agente.id, accion.id, "429-broker", nivel=logging.WARNING)
            raise ErrorBroker(
                429, "Límite de peticiones por minuto", {"Retry-After": str(error.espera_s)}
            ) from None
        except DestinoAlterado:
            self._auditar(agente.id, accion.id, "destino-alterado", nivel=logging.ERROR)
            raise ErrorBroker(502, "La petición no coincide con el destino declarado") from None
        except Bloqueado as error:
            # SPEC-0004 E1, E6: destino fuera de la allowlist, IP no pública o DLP.
            if isinstance(error, BloqueadoEnBroker):
                # Lo que solo vio el broker (IP no pública, un secreto suyo) se cuenta aquí también.
                self.salida.contar_bloqueo(error)
            self._auditar(agente.id, accion.id, f"403-{error.resultado}", nivel=logging.WARNING)
            raise ErrorBroker(403, error.detalle) from None
        except ErrorExterno as error:
            self._auditar(agente.id, accion.id, str(error.codigo), inicio)
            raise ErrorBroker(error.codigo, error.motivo) from None

        cabeceras, limpiado = resultado.cabeceras, resultado.limpiado
        self._auditar(
            agente.id,
            accion.id,
            str(resultado.estado),
            inicio,
            nivel=logging.WARNING if limpiado else logging.INFO,
            limpiado=limpiado,
        )
        # SPEC-0005 E7: la respuesta contamina la sesión salvo `respuesta: confiable`.
        try:
            campos = await self.contencion.ingerir_respuesta(
                sesion,
                agente,
                "herramienta",
                decodificar_cuerpo(resultado.cuerpo, cabeceras),
                cabeceras.get("content-type", ""),
                confiable=accion.respuesta == "confiable",
            )
        except Contenida as error:
            raise ErrorBroker(error.codigo, error.detalle) from None
        return RespuestaAccion(
            estado=resultado.estado, cabeceras=cabeceras, limpiado=limpiado, **campos
        )

    async def _aprobar(
        self,
        agente: Agente,
        sesion: Sesion,
        accion: Accion,
        valores: dict[str, Valor],
        motivo: Motivo,
        boleto: str | None,
        por_huella: bool = False,
        requiere_firma: bool = False,
    ) -> str:
        """La huella lleva los valores ya validados: el reintento debe pedir exactamente lo
        aprobado (E8). `Pendiente` sube hasta la ruta, que responde 202. Devuelve el id de la
        solicitud consumida (SPEC-0015 P-06).

        SPEC-0015 P-02: si la solicitud pendiente pide firma, se anuncia al broker antes de
        responder `202`; cada reintento la vuelve a anunciar (repara un broker reiniciado)."""
        try:
            return await self.puerta.exigir(
                agente.id,
                sesion,
                accion.id,
                accion.metodo,
                {"accion": accion.id, "metodo": accion.metodo, "valores": dict(valores)},
                valores,
                motivo,
                boleto,
                por_huella,
                requiere_firma,
            )
        except Rechazada as error:
            self._auditar(agente.id, accion.id, f"{error.codigo}-aprobacion", nivel=logging.WARNING)
            raise ErrorBroker(error.codigo, error.detalle) from None
        except Pendiente as pendiente:
            if pendiente.solicitud.requiere_firma:
                await self._anunciar(agente.id, accion, valores, pendiente.solicitud)
            raise

    async def _anunciar(
        self, agente: str, accion: Accion, valores: dict[str, Valor], solicitud: Solicitud
    ) -> None:
        """E1. `vence`: el último momento en que la acción puede ejecutarse (la decisión más el
        boleto, P-03). Si falla, al log: el agente recibe su `202` igual y la solicitud no se
        podrá firmar hasta que el agente reintente."""
        vence = solicitud.vence + timedelta(minutes=self.puerta.config.minutos_boleto)
        try:
            await self.ejecutor.anunciar(solicitud.id, accion, valores, agente, vence)
        except BrokerNoDisponible:
            self._auditar(agente, accion.id, "anuncio-503-broker", nivel=logging.WARNING)
        except AnuncioNoAceptado as error:
            self._auditar(agente, accion.id, f"anuncio-{error.motivo}", nivel=logging.WARNING)

    async def firmada_por(self, solicitud: str) -> tuple[bool, str | None]:
        """SPEC-0015 E6, P-07: lo que la puerta pregunta al aprobar. `BrokerNoDisponible` sube:
        la puerta responde `503`."""
        return await self.ejecutor.firmada_por(solicitud)

    async def verificacion(self) -> EstadoVerificacion | None:
        """SPEC-0014 P-05: lo que informa el broker aparte. `None` en modo integrado, con un
        broker anterior o si no responde (sin informe no se puede firmar)."""
        try:
            return await self.ejecutor.verificacion()
        except BrokerNoDisponible:
            return None

    async def _requiere_firma(self, id_accion: str, aprobacion: str) -> bool:
        """P-05: solo acciones `siempre` en modo aparte. Si el broker no responde, se pide (el
        lado seguro: a lo sumo una firma de más); con un broker anterior o apagada, no."""
        if not self.ejecutor.remoto or aprobacion != "siempre":
            return False
        try:
            verificacion = await self.ejecutor.verificacion()
        except BrokerNoDisponible:
            return True
        if verificacion is None:
            return False
        return verificacion.error is not None or (
            verificacion.verificada and id_accion in verificacion.acciones_siempre
        )

    def problema_notificador(self, id_accion: str) -> str | None:
        """SPEC-0006 E13: la acción de `notificar` debe existir, ser POST, no pedir aprobación y
        recibir un único texto `texto`. `None` si sirve."""
        if self.config is None:
            return "`notificar` necesita el Secret Broker configurado"
        accion = self.config.accion(id_accion)
        if accion is None:
            return f"`notificar` nombra una acción que no existe: «{id_accion}»"
        if accion.metodo != "POST" or accion.aprobacion != "nunca":
            return "la acción de `notificar` debe ser POST con `aprobacion: nunca`"
        texto = accion.parametros.get("texto")
        otros = [p for nombre, p in accion.parametros.items() if nombre != "texto"]
        if texto is None or texto.tipo != "texto" or any(p.requerido for p in otros):
            return "la acción de `notificar` debe recibir un parámetro de texto `texto`"
        return None

    async def notificar(self, id_accion: str, texto: str) -> None:
        """SPEC-0006 E13: AgentGuard ejecuta la acción por su cuenta, sin agente ni sesión. Pasa
        por la misma salida (allowlist, DLP); la respuesta no entra a ningún contexto."""
        accion = None if self.config is None else self.config.accion(id_accion)
        if accion is None:
            raise ErrorBroker(503, "Acción de notificación no disponible")
        valores = validar_parametros(accion, {"texto": texto})
        try:
            resultado = await self.ejecutor.ejecutar(accion, valores, "agentguard")
        except SinSecreto:
            raise ErrorBroker(503, "La acción de notificación no tiene su secreto") from None
        except (BrokerNoDisponible, AccionDesconocida, LimiteBroker):
            raise ErrorBroker(503, "Acción de notificación no disponible") from None
        self._auditar("agentguard", accion.id, f"notificacion-{resultado.estado}")

    async def estado(self) -> dict[str, Any]:
        """Para quien opera (E11, E15; SPEC-0004 E3; SPEC-0010 E17). Nombres y si están cargados.
        Nunca valores. En modo aparte, lo que dice el broker; si no responde, igual se muestra el
        resto."""
        modo = "aparte" if self.ejecutor.remoto else "integrado"
        informe = await self.ejecutor.estado()
        broker = (
            {"alcanzable": informe["error"] is None, "error": informe["error"]}
            if self.ejecutor.remoto
            else None
        )
        avisos: list[str] = []
        if self.descartados:
            avisos.append(
                "Hay secretos en el proceso principal: van solo en el broker "
                f"({', '.join(sorted(self.descartados))}). Se ignoraron."
            )
        canal: EstadoCanal | None = informe.get("canal")
        if canal is not None:
            avisos.extend(_avisos_canal(canal, informe.get("aprobacion")))
        canal_json = None if canal is None else canal.model_dump(mode="json")
        fuente = informe.get("fuente")
        if fuente and fuente.get("ignorados"):
            avisos.append(
                "El broker lee los secretos del gestor e ignoró los del entorno "
                f"({', '.join(fuente['ignorados'])})."
            )
        if self.config is None:
            return {
                "configurado": False,
                "error": self.error,
                "modo": modo,
                "broker": broker,
                "canal": canal_json,
                "fuente": fuente,
                "aprobacion": informe.get("aprobacion"),
                "acciones": [],
                "agentes": [],
                "secretos": [],
                "avisos": avisos,
            }
        if not self.ejecutor.remoto:
            avisos.append(AVISO_INTEGRADO)
        cargados = frozenset(informe["secretos"])
        usos = Counter(accion.secreto for accion in self.config.acciones if accion.secreto)
        avisos.extend(
            f"El secreto «{nombre}» lo usan {veces} acciones: "
            "usa un token de alcance mínimo por acción."
            for nombre, veces in sorted(usos.items())
            if veces > 1
        )
        if informe["acciones"] is not None:
            # Caso borde: las dos copias de SECRETOS_CONFIG no coinciden.
            aqui = {accion.id for accion in self.config.acciones}
            alla = set(informe["acciones"])
            if aqui != alla:
                diferentes = ", ".join(sorted(aqui ^ alla)[:10])
                avisos.append(
                    f"La configuración de acciones no coincide con la del broker: {diferentes}."
                )
        if self.agentes.identidades.admin_obsoleto:
            avisos.append(AVISO_ADMIN_OBSOLETO)
        bloqueadas = {a.id for a in self.config.acciones if not self.salida.permite(a.url)}
        if bloqueadas:
            avisos.append(
                f"{len(bloqueadas)} acción(es) con un host fuera de la allowlist de egresos."
            )
        return {
            "configurado": True,
            "error": None,
            "modo": modo,
            "broker": broker,
            "canal": canal_json,
            "fuente": fuente,
            # SPEC-0014 E12: si el broker aparte verifica las aprobaciones; nunca claves.
            "aprobacion": informe.get("aprobacion"),
            "acciones": [
                {
                    "id": a.id,
                    "descripcion": a.descripcion,
                    "secreto": a.secreto,
                    "host": urlsplit(a.url).hostname,
                    "bloqueada_por_egresos": a.id in bloqueadas,
                    "aprobacion": a.aprobacion,
                    "disponible": (a.secreto is None or a.secreto in cargados)
                    and a.id not in bloqueadas,
                }
                for a in self.config.acciones
            ],
            "agentes": [
                {
                    "id": g.id,
                    "acciones": g.acciones,
                    "max_por_minuto": g.max_por_minuto,
                    "web": g.web,
                    "token_cargado": self.agentes.identidades.token_cargado(g.id),
                }
                for g in self.config.agentes
            ],
            "secretos": [
                {
                    "nombre": nombre,
                    "cargado": nombre in cargados,
                    "compartido": usos[nombre] > 1,
                    "acciones": sorted(a.id for a in self.config.acciones if a.secreto == nombre),
                }
                for nombre in sorted(usos)
            ],
            "avisos": avisos,
        }

    def _auditar(
        self,
        agente: str,
        accion: str,
        resultado: str,
        inicio: float | None = None,
        nivel: int = logging.INFO,
        limpiado: bool = False,
    ) -> None:
        """Una línea JSON por ejecución (E14, D-03). Sin parámetros, cuerpo ni cabeceras."""
        registro: dict[str, Any] = {"agente": agente, "accion": accion, "resultado": resultado}
        if inicio is not None:
            registro["ms"] = round((time.perf_counter() - inicio) * 1000)
        if limpiado:
            registro["limpiado"] = True
        auditoria.log(nivel, json.dumps(registro, ensure_ascii=False))


def cargar_validada(ruta: Path, http_local: bool = False) -> ConfiguracionBroker:
    """La configuración con las reglas que no caben en el esquema (E8: http solo hacia localhost
    en desarrollo). La usan el proceso principal y el broker aparte. Lanza
    `ConfiguracionBrokerInvalida`."""
    config = cargar_configuracion(ruta)
    for accion in config.acciones:
        partes = urlsplit(accion.url)
        if partes.scheme == "http" and not (http_local and partes.hostname in HOSTS_LOCALES):
            raise ConfiguracionBrokerInvalida(
                f"la acción «{accion.id}» usa http: solo se permite https (E8)"
            )
    return config


def crear_broker(
    ruta: Path | None,
    entorno: Mapping[str, str],
    salida: Salida,
    http_local: bool = False,
    contencion: Contencion | None = None,
    puerta: Puerta | None = None,
    ejecutor: Ejecutor | None = None,
) -> SecretBroker:
    """Sin ruta, o con una configuración inválida, el broker queda apagado y AgentGuard arranca
    igual (RF-01). El error va al log y a `/estado`, sin valores. El registro de agentes queda
    vacío, pero la variable obsoleta del token de administración se retira igual.

    `ejecutor`: el remoto del broker aparte (SPEC-0010). Sin él, modo integrado: los secretos se
    leen de `entorno` y viven en este proceso (D-02). Con él, los secretos que lleguen igual se
    retiran del entorno y se descartan sin conservar el valor (E2)."""
    fuente = FuenteEntorno(entorno)
    descartados: frozenset[str] = frozenset()
    if ejecutor is None:
        ejecutor = EjecutorLocal(fuente, salida)
    else:
        descartados = fuente.nombres() | fuente.rechazados
        del fuente  # E2: ningún valor queda alcanzable desde la app
        if descartados:
            logger.warning(
                "Secretos en el proceso principal con el broker aparte: se ignoran (%s)",
                ", ".join(f"AGENTGUARD_SECRETO_{n.upper()}" for n in sorted(descartados)),
            )
    broker = _crear(ruta, entorno, salida, http_local, contencion, puerta, ejecutor)
    broker.descartados = descartados
    return broker


def _crear(
    ruta: Path | None,
    entorno: Mapping[str, str],
    salida: Salida,
    http_local: bool,
    contencion: Contencion | None,
    puerta: Puerta | None,
    ejecutor: Ejecutor,
) -> SecretBroker:
    if ruta is None:
        sin_agentes = RegistroAgentes([], entorno)
        return SecretBroker(
            None,
            ejecutor,
            sin_agentes,
            salida,
            "SECRETOS_CONFIG no está definido",
            contencion,
            puerta,
        )
    try:
        config = cargar_validada(ruta, http_local)
    except ConfiguracionBrokerInvalida as error:
        logger.error("Secret Broker deshabilitado: %s", error)
        return SecretBroker(
            None, ejecutor, RegistroAgentes([], entorno), salida, str(error), contencion, puerta
        )
    agentes = RegistroAgentes(config.agentes, entorno)
    if isinstance(ejecutor, EjecutorLocal):
        faltan = sorted(
            {a.secreto for a in config.acciones if a.secreto} - ejecutor.fuente.nombres()
        )
        if faltan:
            logger.warning("Secretos sin cargar: %s", ", ".join(faltan))
    return SecretBroker(config, ejecutor, agentes, salida, contencion=contencion, puerta=puerta)
