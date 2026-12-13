"""La fachada de la contención (SPEC-0005 H2, H3): la usan el broker y el egreso web.

No conoce el registro de agentes ni la red: recibe el `Agente` ya identificado. Así se crea antes
que el broker y las dependencias quedan en un solo sentido (RF-03).
"""

import asyncio
import dataclasses
import json
import logging
from collections import Counter
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Any

from app.agentes import Agente
from app.core.errores import ServicioNoDisponible
from app.inyeccion.config import (
    ConfiguracionInyeccion,
    ConfiguracionInyeccionInvalida,
    Origen,
    cargar_configuracion,
)
from app.inyeccion.inspector import Inspector, Resultado, Senal
from app.inyeccion.reglas import REGLAS, Tipo
from app.inyeccion.sesiones import (
    AlmacenSesiones,
    DemasiadasSesiones,
    Sesion,
    SesionDesconocida,
    Sesiones,
)
from app.opinion import SegundaOpinion

logger = logging.getLogger("agentguard.inyeccion")
auditoria = logging.getLogger("agentguard.inyeccion.auditoria")

CABECERA_SESION = "X-AgentGuard-Sesion"
# Sobre este tamaño la inspección corre en un hilo aparte (mismo criterio que el DLP).
UMBRAL_HILO = 64 * 1024
METODOS_SIN_EFECTO = frozenset({"GET"})  # D-02
REGLA_MODELO = "iny.modelo"  # SPEC-0013 E6


class Contenida(Exception):
    """Error que el broker y el egreso web traducen a su respuesta. Sin valores del agente.

    `motivo="sesion_contaminada"` (con `origen`) marca el único bloqueo que la aprobación humana
    puede levantar (SPEC-0006 E1): el broker y el egreso web lo convierten en una solicitud."""

    def __init__(
        self, codigo: int, detalle: Any, motivo: str | None = None, origen: str | None = None
    ) -> None:
        super().__init__(str(codigo))
        self.codigo, self.detalle = codigo, detalle
        self.motivo, self.origen = motivo, origen


SESION_DESCONOCIDA = Contenida(409, "Sesión desconocida: abre una nueva")
# SPEC-0017 D-02: la acción ya salió pero no se pudo guardar que la respuesta contamina la sesión.
# Entregarla sería dejar entrar contenido no confiable sin marca; reintentar repetiría el efecto.
RESPUESTA_NO_ENTREGADA = (
    "La respuesta no se entregó: no se pudo guardar el estado de la sesión. "
    "La acción ya se ejecutó en el destino: no la repitas sin revisarlo."
)


class Contencion:
    def __init__(
        self,
        config: ConfiguracionInyeccion | None = None,
        error: str | None = None,
        sesiones: Sesiones | None = None,
        opinion: SegundaOpinion | None = None,
        almacen: AlmacenSesiones | None = None,
    ) -> None:
        """`error`: la configuración era inválida. La contención sigue con los valores por
        defecto (lo seguro) y las rutas del módulo responden `503` hasta corregirla.

        `opinion`: la segunda opinión (SPEC-0013); apagada si no viene. `almacen`: dónde viven las
        sesiones (SPEC-0017); sin él, ninguna petición con sesión se ejecuta (`503`)."""
        self.config = config or ConfiguracionInyeccion()
        self.error = error
        self.opinion = opinion or SegundaOpinion()
        self.inspector = Inspector(self.config.modos, self.config.marcadores)
        self.sesiones = sesiones or Sesiones(almacen, self.config.ttl_minutos * 60)
        self.contadores: Counter[str] = Counter()

    # --- sesiones

    async def sesion(self, agente: Agente, id_sesion: str | None) -> Sesion:
        try:
            return await self.sesiones.resolver(agente.id, id_sesion)
        except SesionDesconocida:
            self._auditar(agente.id, None, "409-sesion")
            raise SESION_DESCONOCIDA from None

    async def abrir(
        self,
        agente: Agente,
        acciones: Sequence[str] | None,
        hosts: Sequence[str] | None,
        version_mcp: str | None = None,
    ) -> Sesion:
        if acciones is not None and not set(acciones) <= set(agente.acciones):
            raise Contenida(403, "La sesión pide acciones que el agente no tiene")
        if hosts is not None and not set(hosts) <= set(agente.web):
            raise Contenida(403, "La sesión pide hosts que el agente no tiene")
        try:
            sesion = await self.sesiones.abrir(
                agente.id,
                None if acciones is None else frozenset(acciones),
                None if hosts is None else tuple(dict.fromkeys(hosts)),
                version_mcp,
            )
        except DemasiadasSesiones:
            self._auditar(agente.id, None, "429-sesiones")
            raise Contenida(429, "Demasiadas sesiones abiertas") from None
        self._auditar(agente.id, sesion, "abierta")
        return sesion

    def al_cerrar(self, aviso: Callable[[Sesion], None]) -> None:
        """`aviso(sesion)` cuando una sesión se cierra o vence (SPEC-0006 E11)."""
        self.sesiones.al_retirar.append(aviso)

    async def cerrar(self, id_sesion: str, agente: Agente | None, por: str | None = None) -> bool:
        """`agente`: solo la suya. Sin `agente`, cualquiera; `por` es quien la cierra (el usuario
        de la persona, SPEC-0009 E7)."""
        cerrada = await self.sesiones.cerrar(id_sesion, None if agente is None else agente.id)
        if cerrada is None:
            return False
        # `agente` es el dueño de la sesión; `por` solo va cuando la cierra una persona.
        extra: dict[str, Any] = {} if por is None else {"por": por}
        self._auditar(cerrada.agente, cerrada, "cerrada", **extra)
        return True

    # --- autorizar (antes de enviar)

    def autorizar_accion(self, sesion: Sesion, accion: str, metodo: str) -> None:
        if sesion.acciones is not None and accion not in sesion.acciones:
            self._bloquear(sesion, "fuera_de_sesion", accion)
            raise Contenida(403, "Acción fuera de la sesión")
        self._efecto(sesion, metodo, accion)

    def autorizar_web(self, sesion: Sesion, metodo: str) -> None:
        self._efecto(sesion, metodo, "web")

    def _efecto(self, sesion: Sesion, metodo: str, destino: str) -> None:
        if sesion.contaminacion is not None and metodo.upper() not in METODOS_SIN_EFECTO:
            self._bloquear(sesion, "sesion_contaminada", destino)
            raise Contenida(
                403,
                {
                    "mensaje": "Sesión contaminada: acción con efecto bloqueada",
                    "origen": sesion.contaminacion.origen,
                },
                motivo="sesion_contaminada",
                origen=sesion.contaminacion.origen,
            )

    def acciones_visibles(self, sesion: Sesion, acciones: Sequence[str]) -> list[str]:
        """E10: el catálogo MCP con sesión lista solo lo que la sesión puede usar. Las acciones
        con efecto de una sesión contaminada siguen listadas: el `403` explica por qué."""
        if sesion.acciones is None:
            return list(acciones)
        return [accion for accion in acciones if accion in sesion.acciones]

    # --- ingerir (después de recibir)

    async def ingerir(
        self,
        sesion: Sesion,
        agente: Agente,
        origen: Origen,
        contenido: Any,
        tipo: Tipo = "texto",
        confiable: bool = False,
        esperar: bool = False,
    ) -> Resultado | None:
        """Contamina (salvo contenido confiable) e inspecciona lo que va a entrar al contexto.

        `contenido`: texto, JSON decodificado o `None` (un cuerpo binario: contamina igual, no se
        inspecciona). Se contamina **antes** de inspeccionar y aunque después se bloquee: es más
        simple de razonar y falla del lado seguro.

        `esperar`: quien llama quiere el veredicto del modelo en el resultado (SPEC-0018 E3).
        """
        if not self.es_confiable(agente, origen, confiable):
            if await self.sesiones.contaminar(sesion, origen):
                self.contadores["contaminaciones"] += 1
                self._auditar(agente.id, sesion, "contaminada", origen=origen)
        if contenido is None:
            return None
        if _tamano(contenido) > UMBRAL_HILO:
            resultado = await asyncio.to_thread(
                self.inspector.inspeccionar, contenido, tipo, agente.acciones
            )
        else:
            resultado = self.inspector.inspeccionar(contenido, tipo, agente.acciones)
        # SPEC-0013: antes de contar y de bloquear, para que `iny.modelo` cuente como las demás.
        resultado = await self._opinar(sesion, agente, origen, confiable, resultado, esperar)
        vistas = (*resultado.senales, *resultado.observadas)
        for senal in vistas:
            self.contadores[senal.regla] += 1
        if vistas:
            await self.sesiones.anotar(sesion, {s.regla: s.conteo for s in vistas})
            self._auditar(
                agente.id,
                sesion,
                "senales",
                origen=origen,
                reglas=[s.regla for s in (*resultado.senales, *resultado.observadas)],
                nivel=logging.WARNING,
            )
        if resultado.bloqueadas:
            self._bloquear(sesion, "contenido_bloqueado", origen)
            raise Contenida(
                403,
                {
                    "mensaje": "Contenido bloqueado por inyección",
                    "reglas": list(resultado.bloqueadas),
                },
            )
        return resultado

    async def _opinar(
        self,
        sesion: Sesion,
        agente: Agente,
        origen: Origen,
        confiable: bool,
        resultado: Resultado,
        esperar: bool,
    ) -> Resultado:
        """SPEC-0013 H2. Solo suma: `limpio` o sin opinión devuelven el mismo `Resultado` (E8,
        E10). El modelo ve el texto ya saneado y truncado (E9, RF-06).

        SPEC-0018 H1: solo se espera al modelo si su respuesta puede cambiar una decisión:
        `bloquear`, o `marcar` en una sesión que sigue limpia."""
        if self.opinion.para_inyeccion is None:
            return resultado
        contenido = resultado.contenido
        texto = (
            contenido if isinstance(contenido, str) else json.dumps(contenido, ensure_ascii=False)
        )
        modo = self.inspector.modos[REGLA_MODELO]
        veredicto = self.opinion.inyeccion_en_cache(texto)
        if veredicto is None:
            decide = modo == "bloquear" or (modo == "marcar" and not sesion.contaminada)
            if not (esperar or decide):
                self.opinion.en_fondo(texto, partial(self._anotar_modelo, sesion, agente, origen))
                return resultado
            veredicto = await self.opinion.inyeccion(texto)
        if veredicto is not True:
            return resultado
        self.opinion.anotar_suma()
        senal = Senal(REGLA_MODELO, 1)
        if modo == "observar":
            return dataclasses.replace(resultado, observadas=(*resultado.observadas, senal))
        # E7: en un origen confiable es la única señal que contamina; en uno no confiable la
        # sesión ya lo está. `observar` es solo auditoría: no contamina.
        if self.es_confiable(agente, origen, confiable) and await self.sesiones.contaminar(
            sesion, origen
        ):
            self.contadores["contaminaciones"] += 1
            self._auditar(agente.id, sesion, "contaminada", origen=origen, regla=REGLA_MODELO)
        return dataclasses.replace(
            resultado,
            senales=(*resultado.senales, senal),
            nivel="sospechosa" if resultado.nivel == "ninguna" else resultado.nivel,
            bloqueadas=(*resultado.bloqueadas, REGLA_MODELO)
            if modo == "bloquear"
            else resultado.bloqueadas,
        )

    async def _anotar_modelo(self, sesion: Sesion, agente: Agente, origen: Origen) -> None:
        """SPEC-0018 E2: la señal que llegó después de entregar el contenido. No contamina (RF-03):
        solo se consulta en segundo plano cuando eso ya no cambia nada."""
        self.opinion.anotar_suma()
        self.contadores[REGLA_MODELO] += 1
        try:
            await self.sesiones.anotar(sesion, {REGLA_MODELO: 1})
        except ServicioNoDisponible:
            logger.warning("Base caída: una señal tardía no quedó anotada en la sesión")
        self._auditar(
            agente.id,
            sesion,
            "senales",
            origen=origen,
            reglas=[REGLA_MODELO],
            nivel=logging.WARNING,
        )

    def es_confiable(self, agente: Agente, origen: Origen, confiable: bool = False) -> bool:
        if origen == "web":
            return False  # E7: el egreso web contamina siempre
        return confiable or origen in self.config.origenes_confiables.get(agente.id, [])

    async def ingerir_respuesta(
        self,
        sesion: Sesion,
        agente: Agente,
        origen: Origen,
        decodificado: dict[str, Any],
        content_type: str,
        confiable: bool = False,
    ) -> dict[str, Any]:
        """Para el broker y el egreso web: recibe `decodificar_cuerpo(...)` y devuelve los campos
        de la respuesta al agente, con el cuerpo saneado, `origen`, `inspeccion` y `marcado`.

        Si la base falla aquí (la acción ya salió), la respuesta no se entrega: `Contenida(424)`."""
        try:
            resultado = await self.ingerir(
                sesion,
                agente,
                origen,
                decodificado.get("cuerpo"),
                tipo_de(content_type, decodificado.get("cuerpo")),
                confiable,
            )
        except ServicioNoDisponible:
            # D-02: solo aquí, donde ya se envió. Sin envío (inspección) sigue siendo 503.
            self._auditar(agente.id, sesion, "424-sin-marca", nivel=logging.ERROR)
            raise Contenida(424, RESPUESTA_NO_ENTREGADA) from None
        campos = dict(decodificado)
        campos["origen"] = (
            "confiable" if self.es_confiable(agente, origen, confiable) else "no_confiable"
        )
        if resultado is not None:
            campos["cuerpo"] = resultado.contenido
            campos["inspeccion"] = resultado.respuesta()
            campos["marcado"] = resultado.marcado
        return campos

    # --- estado y auditoría

    async def estado(self, agentes: Sequence[Agente]) -> dict[str, Any]:
        """E12: nunca contenido ni ids completos de sesión (son una capacidad del runtime)."""
        conocidos = {agente.id for agente in agentes}
        sesiones = await self.sesiones.activas()
        return {
            "configurado": self.error is None,
            "error": self.error,
            "reglas": [
                {
                    "id": regla,
                    "modo": self.inspector.modos[regla],
                    "detecciones": self.contadores[regla],
                }
                for regla in REGLAS
            ],
            "marcadores": self.inspector.cantidad_marcadores,
            "ttl_minutos": self.config.ttl_minutos,
            "origenes_confiables": {
                agente: origenes for agente, origenes in self.config.origenes_confiables.items()
            },
            "sesiones": [
                {
                    "id": _corto(sesion),
                    "agente": sesion.agente,
                    "implicita": sesion.implicita,
                    "acotada": sesion.acciones is not None or sesion.hosts is not None,
                    "contaminada": sesion.contaminada,
                    "origen": sesion.contaminacion.origen if sesion.contaminacion else None,
                    "desde": sesion.contaminacion.desde.isoformat()
                    if sesion.contaminacion
                    else None,
                }
                for sesion in sesiones
            ],
            "contadores": {
                "sesiones_activas": len(sesiones),
                "sesiones_contaminadas": sum(1 for s in sesiones if s.contaminada),
                "contaminaciones": self.contadores["contaminaciones"],
                "bloqueos_sesion_contaminada": self.contadores["sesion_contaminada"],
                "bloqueos_fuera_de_sesion": self.contadores["fuera_de_sesion"],
                "bloqueos_contenido": self.contadores["contenido_bloqueado"],
            },
            "avisos": [
                f"`origenes_confiables` nombra un agente que no existe: «{agente}»."
                for agente in sorted(set(self.config.origenes_confiables) - conocidos)
            ],
            "segunda_opinion": self.opinion.estado(),  # SPEC-0013 E13
        }

    def _bloquear(self, sesion: Sesion, motivo: str, destino: str) -> None:
        self.contadores[motivo] += 1
        self._auditar(
            sesion.agente, sesion, f"403-{motivo}", destino=destino[:128], nivel=logging.WARNING
        )

    @staticmethod
    def _auditar(
        agente: str,
        sesion: Sesion | None,
        resultado: str,
        nivel: int = logging.INFO,
        **extra: Any,
    ) -> None:
        """Una línea JSON por evento. Sin contenido ni fragmentos (E4); la sesión, abreviada."""
        registro: dict[str, Any] = {"agente": agente, "resultado": resultado}
        if sesion is not None:
            registro["sesion"] = _corto(sesion)
        registro.update(extra)
        auditoria.log(nivel, json.dumps(registro, ensure_ascii=False))


def tipo_de(content_type: str, cuerpo: Any = None) -> Tipo:
    """Por el `content-type` y, si dice otra cosa, por el comienzo del cuerpo: quien controla el
    servidor elige la cabecera, y servir HTML como `text/plain` no debe esquivar `iny.oculto`
    (lo encontró la prueba manual: httpbin sirve `/base64` así)."""
    tipo = content_type.lower()
    if "html" in tipo:
        return "html"
    if isinstance(cuerpo, str):
        comienzo = cuerpo[:512].lstrip().lower()
        if comienzo.startswith(("<!doctype html", "<html")):
            return "html"
    if "markdown" in tipo:
        return "markdown"
    return "texto"


def _corto(sesion: Sesion) -> str:
    return sesion.corta


def _tamano(contenido: Any) -> int:
    if isinstance(contenido, str):
        return len(contenido)
    try:
        return len(json.dumps(contenido, ensure_ascii=False))
    except (TypeError, ValueError):
        return UMBRAL_HILO + 1


def crear_contencion(
    ruta: Path | None,
    opinion: SegundaOpinion | None = None,
    almacen: AlmacenSesiones | None = None,
) -> Contencion:
    """Sin archivo: valores por defecto (RF-01). Con uno inválido: valores por defecto para la
    contención y `503` en las rutas del módulo; el motivo va al log y a `/inyeccion/estado`."""
    if ruta is None:
        return Contencion(opinion=opinion, almacen=almacen)
    try:
        return Contencion(cargar_configuracion(ruta), opinion=opinion, almacen=almacen)
    except ConfiguracionInyeccionInvalida as error:
        logger.error("Contención con valores por defecto, configuración inválida: %s", error)
        return Contencion(error=str(error), opinion=opinion, almacen=almacen)
