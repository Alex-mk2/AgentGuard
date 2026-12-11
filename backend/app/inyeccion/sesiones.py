"""Sesiones y contaminación (SPEC-0005 H2, H3, RF-04).

Una sesión es un contexto del modelo: lo que entró en ella sigue ahí hasta que el runtime la
descarta. Por eso la contaminación no se limpia desde el agente, y un id que no se encuentra
(vencido, de otro agente o perdido en un reinicio) **falla cerrado** en vez de caer en otra sesión.
"""

import hashlib
import logging
import re
import secrets
import time
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol

MAX_POR_AGENTE = 100
MAX_TOTAL = 10_000
PREFIJO_IMPLICITA = "implicita:"
_FORMA_ID = re.compile(r"^[A-Za-z0-9_-]{16,64}$")

logger = logging.getLogger("agentguard.inyeccion")


class SesionDesconocida(Exception):
    """El id no existe, venció o es de otro agente. Las tres se ven igual desde afuera."""


class DemasiadasSesiones(Exception):
    pass


@dataclass(frozen=True)
class Contaminacion:
    origen: str
    desde: datetime


@dataclass
class Sesion:
    id: str
    agente: str
    implicita: bool
    acciones: frozenset[str] | None  # None: todas las del agente (E10)
    hosts: tuple[str, ...] | None  # None: todos los del agente (E11)
    ultima: float
    creada: datetime = field(default_factory=lambda: datetime.now(UTC))
    contaminacion: Contaminacion | None = None
    # Señales de inyección vistas en la sesión (regla → conteo). Las muestra la aprobación
    # humana para explicar por qué se pide (SPEC-0006 E5); nunca el contenido.
    senales: Counter[str] = field(default_factory=Counter)
    # Versión de MCP negociada: una sesión MCP es una de contención con esta marca (SPEC-0017 P-07).
    version_mcp: str | None = None
    # Lo que ata un boleto de aprobación a esta sesión (SPEC-0006 E8). Lleva la hora de creación
    # porque la implícita reusa su id al vencer: un boleto de la anterior no sirve en la nueva.
    huella: bytes = b""

    def __post_init__(self) -> None:
        if not self.huella:
            texto = f"{self.id}\n{self.creada.isoformat()}"
            self.huella = hashlib.sha256(texto.encode("utf-8")).digest()

    @property
    def contaminada(self) -> bool:
        return self.contaminacion is not None

    @property
    def corta(self) -> str:
        """Para mostrar y auditar: el id completo es una capacidad del runtime."""
        return self.id if self.implicita else f"{self.id[:8]}…"


class AlmacenSesiones(Protocol):
    """Dónde viven las sesiones (SPEC-0017). Todas las lecturas y escrituras son atómicas.

    `limite`: lo que no se usó desde entonces venció. `Sesion.id` es el que dio quien llama, salvo
    en `activas` y `barrer`, que no lo tienen: ahí es la forma abreviada. La implementación en
    Postgres está en `app.inyeccion.almacen`."""

    async def tocar(
        self, id_sesion: str, agente: str, ahora: datetime, limite: datetime
    ) -> Sesion | None:
        """Renueva y devuelve la sesión del agente; `None` si no está, venció o es de otro."""
        ...

    async def crear(self, sesion: Sesion, ahora: datetime) -> Sesion:
        """Guarda la sesión. Si ya estaba (dos peticiones crearon la implícita a la vez),
        devuelve la que estaba."""
        ...

    async def contaminar(self, sesion: Sesion, origen: str, ahora: datetime) -> bool:
        """`True` si la sesión estaba limpia: la primera contaminación es la que vale. Una
        implícita que ya no está (la cerraron durante la petición) vuelve contaminada."""
        ...

    async def anotar(self, sesion: Sesion, senales: Mapping[str, int]) -> None: ...

    async def contar(self, agente: str, limite: datetime) -> tuple[int, int]:
        """Sesiones explícitas vigentes: las del agente y el total."""
        ...

    async def cerrar(self, id_sesion: str, agente: str | None, limite: datetime) -> Sesion | None:
        """La retira si está vigente y es del agente (`None`: de quien sea)."""
        ...

    async def retirar_vencida(self, id_sesion: str, limite: datetime) -> Sesion | None: ...

    async def barrer(self, limite: datetime) -> list[Sesion]:
        """Retira todas las vencidas y las devuelve."""
        ...

    async def activas(self, limite: datetime) -> list[Sesion]: ...


class Sesiones:
    def __init__(
        self,
        ttl_s: float,
        reloj: Callable[[], float] = time.monotonic,
        max_por_agente: int = MAX_POR_AGENTE,
        max_total: int = MAX_TOTAL,
    ) -> None:
        self.ttl_s, self.reloj = ttl_s, reloj
        self.max_por_agente, self.max_total = max_por_agente, max_total
        self._explicitas: dict[str, Sesion] = {}
        self._implicitas: dict[str, Sesion] = {}
        # Avisos al retirar una sesión (cerrada o vencida): SPEC-0006 E11 cancela sus solicitudes
        # de aprobación. Así este módulo no importa el de aprobación (RF-03).
        self.al_retirar: list[Callable[[Sesion], None]] = []

    async def abrir(
        self,
        agente: str,
        acciones: frozenset[str] | None,
        hosts: tuple[str, ...] | None,
        version_mcp: str | None = None,
    ) -> Sesion:
        self._barrer()
        if len(self._explicitas) >= self.max_total or (
            sum(1 for s in self._explicitas.values() if s.agente == agente) >= self.max_por_agente
        ):
            raise DemasiadasSesiones
        id_sesion = secrets.token_urlsafe(24)
        sesion = Sesion(
            id_sesion, agente, False, acciones, hosts, self.reloj(), version_mcp=version_mcp
        )
        self._explicitas[id_sesion] = sesion
        return sesion

    async def resolver(self, agente: str, id_sesion: str | None) -> Sesion:
        """Sin id, la implícita del agente. Con id, solo una explícita vigente del mismo agente."""
        ahora = self.reloj()
        if id_sesion is None:
            sesion = self._implicitas.get(agente)
            if sesion is not None and self._vencida(sesion, ahora):
                self._avisar(sesion)
                sesion = None
            if sesion is None:
                # La implícita no tiene un id que el runtime guarde: si venció, empieza limpia.
                sesion = Sesion(f"{PREFIJO_IMPLICITA}{agente}", agente, True, None, None, ahora)
                self._implicitas[agente] = sesion
        else:
            sesion = self._explicitas.get(id_sesion) if _FORMA_ID.match(id_sesion) else None
            if sesion is None or sesion.agente != agente:
                raise SesionDesconocida
            if self._vencida(sesion, ahora):
                del self._explicitas[id_sesion]
                self._avisar(sesion)
                raise SesionDesconocida
        sesion.ultima = ahora
        return sesion

    async def contaminar(self, sesion: Sesion, origen: str) -> bool:
        """True si la sesión estaba limpia. La primera contaminación es la que se conserva."""
        if sesion.contaminacion is not None:
            return False
        sesion.contaminacion = Contaminacion(origen, datetime.now(UTC))
        return True

    async def anotar(self, sesion: Sesion, senales: Mapping[str, int]) -> None:
        """Suma las señales de inyección vistas (regla → conteo)."""
        sesion.senales.update(senales)

    async def cerrar(self, id_sesion: str, agente: str | None = None) -> bool:
        """`agente`: solo cierra si es suya. Sin `agente` (administración) también la implícita."""
        if id_sesion.startswith(PREFIJO_IMPLICITA):
            dueno = id_sesion.removeprefix(PREFIJO_IMPLICITA)
            implicita = self._implicitas.get(dueno) if agente is None else None
            if implicita is None:
                return False
            del self._implicitas[dueno]
            self._avisar(implicita)
            return True
        sesion = self._explicitas.get(id_sesion)
        if sesion is None or (agente is not None and sesion.agente != agente):
            return False
        del self._explicitas[id_sesion]
        self._avisar(sesion)
        return True

    async def activas(self) -> list[Sesion]:
        self._barrer()
        return [*self._implicitas.values(), *self._explicitas.values()]

    def _vencida(self, sesion: Sesion, ahora: float) -> bool:
        return ahora - sesion.ultima > self.ttl_s

    def _barrer(self) -> None:
        ahora = self.reloj()
        for coleccion in (self._explicitas, self._implicitas):
            for clave in [k for k, s in coleccion.items() if self._vencida(s, ahora)]:
                self._avisar(coleccion.pop(clave))

    def _avisar(self, sesion: Sesion) -> None:
        for aviso in self.al_retirar:
            try:
                aviso(sesion)
            except Exception:  # un aviso que falla no impide cerrar ni vencer la sesión
                logger.exception("Falló un aviso al retirar una sesión")
