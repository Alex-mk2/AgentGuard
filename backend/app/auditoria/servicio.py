"""El historial de auditoría (SPEC-0023): agrupa, encola y guarda en segundo plano.

Nada de aquí participa en una decisión ni hace esperar a quien audita. Si guardar falla, el evento
ya está en el log y se cuenta como no guardado (P-1)."""

import asyncio
import json
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from app.auditoria.almacen import AlmacenHistorial, Filtros
from app.auditoria.modelos import Evento
from app.auditoria.oyente import Oyente
from app.core.registro import AUDITADOS

# No termina en `.auditoria` ni está en `AUDITADOS`: sus avisos no vuelven al historial.
logger = logging.getLogger("agentguard.auditoria_bd")

COLA = 10_000  # filas esperando; con la cola llena, lo nuevo se cuenta como no guardado
LOTE = 200
CADA_S = 0.5
VENTANA_S = 60.0
MAX_CLAVES = 100  # eventos agrupables distintos por agente y ventana; el resto va a «otros»
MAX_HORAS = 6_000  # horas de repeticiones por agente y ventana (RF-06)
PURGA_CADA_S = 3600.0
TANDA = 5_000
ESPERA_AL_CERRAR_S = 5.0


def va_sola(evento: Evento) -> bool:
    """RF-06: lo que nunca se agrupa. `ms` = se intentó el envío (ya gastó cupo del agente);
    `solicitud` = la vida de una aprobación; más los ingresos correctos y las cuentas."""
    return (
        "ms" in evento.detalle
        or evento.solicitud is not None
        or evento.parte == "cuentas"
        or (evento.parte == "identidad" and evento.resultado == "ingreso")
    )


def _clave(evento: Evento) -> tuple[Any, ...]:
    """Iguales = todos los campos menos la hora."""
    return (
        evento.parte,
        evento.resultado,
        evento.agente,
        evento.destino,
        evento.sesion,
        evento.persona,
        json.dumps(evento.detalle, sort_keys=True, ensure_ascii=False),
    )


@dataclass
class _Grupo:
    """Las repeticiones de un evento dentro de una ventana."""

    modelo: Evento
    veces: int = 0
    primera: datetime | None = None
    ultima: datetime | None = None
    horas: list[datetime] = field(default_factory=list)

    def sumar(self, cuando: datetime, con_hora: bool) -> None:
        self.veces += 1
        self.primera = self.primera or cuando
        self.ultima = cuando
        if con_hora:
            self.horas.append(cuando)

    def fila(self) -> Evento | None:
        if not self.veces or self.primera is None or self.ultima is None:
            return None
        inicio = self.primera
        return replace(
            self.modelo,
            cuando=self.ultima,
            desde=inicio,
            veces=self.veces,
            horas_ms=tuple((h - inicio) // timedelta(milliseconds=1) for h in self.horas),
        )


@dataclass
class _Ventana:
    """Un minuto de un agente (o de una parte, si el evento no tiene agente)."""

    inicio: float
    grupos: dict[tuple[Any, ...], _Grupo] = field(default_factory=dict)
    otros: dict[tuple[str, str], _Grupo] = field(default_factory=dict)
    horas: int = 0


class Historial:
    def __init__(
        self,
        almacen: AlmacenHistorial,
        retencion_dias: int = 90,
        reloj: Callable[[], float] = time.monotonic,
        ahora: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.almacen = almacen
        self.retencion_dias = retencion_dias
        self.reloj = reloj
        self.ahora = ahora
        self.guardando = True
        self.no_guardados = 0
        self._cola: deque[Evento] = deque()
        self._ventanas: dict[str, _Ventana] = {}
        self._candado = threading.Lock()  # se puede auditar desde otro hilo
        self._oyente = Oyente(self.anotar)
        self._parar = asyncio.Event()
        self._tarea: asyncio.Task[None] | None = None
        self._purga: float | None = None

    # --- anotar (síncrono, sin E/S)

    def anotar(self, evento: Evento) -> None:
        with self._candado:
            if va_sola(evento):
                self._encolar(evento)
            else:
                self._agrupar(evento)

    def _encolar(self, fila: Evento) -> None:
        if len(self._cola) >= COLA:
            self.no_guardados += fila.veces
        else:
            self._cola.append(fila)

    def _agrupar(self, evento: Evento) -> None:
        """Antes de la cola: una avalancha no la llena ni desplaza a lo que va solo (P-05)."""
        dueno = evento.agente or evento.parte
        ventana = self._ventanas.get(dueno)
        if ventana is not None and self.reloj() - ventana.inicio >= VENTANA_S:
            self._cerrar_ventana(dueno)
            ventana = None
        if ventana is None:
            ventana = self._ventanas[dueno] = _Ventana(self.reloj())
        clave = _clave(evento)
        grupo = ventana.grupos.get(clave)
        if grupo is None:
            if len(ventana.grupos) < MAX_CLAVES:
                ventana.grupos[clave] = _Grupo(evento)
                self._encolar(evento)  # la primera vez, al momento
                return
            resumen = (evento.parte, evento.resultado)
            grupo = ventana.otros.get(resumen)
            if grupo is None:
                modelo = Evento(
                    cuando=evento.cuando,
                    parte=evento.parte,
                    resultado=evento.resultado,
                    agente=evento.agente,
                    destino="(otros)",
                )
                grupo = ventana.otros[resumen] = _Grupo(modelo)
        con_hora = ventana.horas < MAX_HORAS
        ventana.horas += con_hora
        grupo.sumar(evento.cuando, con_hora)

    def _cerrar_ventana(self, dueno: str) -> None:
        ventana = self._ventanas.pop(dueno)
        for grupo in (*ventana.grupos.values(), *ventana.otros.values()):
            fila = grupo.fila()
            if fila is not None:
                self._encolar(fila)

    def cerrar_ventanas(self, todas: bool = False) -> None:
        with self._candado:
            limite = self.reloj() - VENTANA_S
            for dueno in [d for d, v in self._ventanas.items() if todas or v.inicio <= limite]:
                self._cerrar_ventana(dueno)

    # --- guardar y purgar

    async def vaciar(self) -> None:
        """Guarda por lotes todo lo que está en la cola."""
        while True:
            with self._candado:
                lote = [self._cola.popleft() for _ in range(min(LOTE, len(self._cola)))]
            if not lote:
                return
            try:
                await self.almacen.guardar(lote)
            except asyncio.CancelledError:
                self.no_guardados += sum(e.veces for e in lote)
                raise
            except Exception as error:  # solo el tipo: el mensaje puede traer contenido
                self.no_guardados += sum(e.veces for e in lote)
                if self.guardando:
                    logger.warning(
                        "No se pudo guardar la auditoría en la base: %s", type(error).__name__
                    )
                self.guardando = False
            else:
                if not self.guardando:
                    logger.info("La auditoría vuelve a guardarse en la base")
                self.guardando = True

    async def purgar(self) -> None:
        antes_de = self.ahora() - timedelta(days=self.retencion_dias)
        try:
            while await self.almacen.purgar(antes_de, TANDA) == TANDA:
                pass
        except Exception as error:
            logger.warning("No se pudo purgar la auditoría: %s", type(error).__name__)

    # --- ciclo de vida

    async def arrancar(self) -> None:
        """Conecta el oyente a los loggers auditados y arranca la tarea de fondo."""
        for nombre in AUDITADOS:
            logging.getLogger(nombre).addHandler(self._oyente)
        self._parar = asyncio.Event()
        self._tarea = asyncio.create_task(self._correr())

    async def cerrar(self) -> None:
        """Deja de escuchar, cierra las ventanas y guarda lo pendiente, sin esperar de más."""
        for nombre in AUDITADOS:
            logging.getLogger(nombre).removeHandler(self._oyente)
        self._parar.set()
        try:
            await asyncio.wait_for(self._terminar(), ESPERA_AL_CERRAR_S)
        except TimeoutError:
            logger.warning("No se alcanzó a guardar toda la auditoría antes de salir")
        self._tarea = None

    async def _terminar(self) -> None:
        if self._tarea is not None:
            await self._tarea
        self.cerrar_ventanas(todas=True)
        await self.vaciar()

    async def _correr(self) -> None:
        while not self._parar.is_set():
            try:
                if self._purga is None or self.reloj() - self._purga >= PURGA_CADA_S:
                    self._purga = self.reloj()
                    await self.purgar()
                self.cerrar_ventanas()
                await self.vaciar()
            except Exception as error:  # la tarea no puede morir
                logger.warning("Falló la tarea de auditoría: %s", type(error).__name__)
            try:
                await asyncio.wait_for(self._parar.wait(), CADA_S)
            except TimeoutError:
                pass

    # --- consultar

    async def listar(self, filtros: Filtros, limite: int) -> list[Evento]:
        return await self.almacen.listar(filtros, limite)

    async def obtener(self, id_evento: int) -> Evento | None:
        return await self.almacen.obtener(id_evento)

    def estado(self) -> dict[str, Any]:
        return {
            "guardando": self.guardando,
            "no_guardados": self.no_guardados,
            "retencion_dias": self.retencion_dias,
        }
