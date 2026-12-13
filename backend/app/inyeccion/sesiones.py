"""Sesiones y contaminación (SPEC-0005 H2, H3, RF-04).

Una sesión es un contexto del modelo: lo que entró en ella sigue ahí hasta que el runtime la
descarta. Por eso la contaminación no se limpia desde el agente, y un id que no se encuentra
(vencido, cerrado o de otro agente) **falla cerrado** en vez de caer en otra sesión.

Las sesiones viven en un almacén (Postgres en producción, SPEC-0017): un reinicio no las limpia. Sin
almacén o con la base caída, nada de lo que pasa por la contención se ejecuta (`503`, D-01).
"""

import asyncio
import hashlib
import logging
import re
import secrets
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol

from app.core.errores import ServicioNoDisponible

MAX_POR_AGENTE = 100
MAX_TOTAL = 10_000
PREFIJO_IMPLICITA = "implicita:"
BARRIDO_CADA = timedelta(minutes=1)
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


def renovar_desde(ahora: datetime, limite: datetime) -> datetime:
    """Una lectura no escribe mientras `ultima` sea reciente: cada escritura espera el fsync de la
    base y costaba más de lo que vale la precisión. Se renueva cuando pasó 1/30 del TTL (un minuto
    con 30), así que una sesión vence hasta ese margen antes que «TTL desde el último uso»."""
    return ahora - (ahora - limite) / 30


class AlmacenSesiones(Protocol):
    """Dónde viven las sesiones (SPEC-0017). Todas las lecturas y escrituras son atómicas.

    `limite`: lo que no se usó desde entonces venció. `Sesion.id` es el que dio quien llama, salvo
    en `activas` y `barrer`, que no lo tienen: ahí es la forma abreviada. La implementación en
    Postgres está en `app.inyeccion.almacen`."""

    async def tocar(
        self, id_sesion: str, agente: str, ahora: datetime, limite: datetime
    ) -> Sesion | None:
        """Devuelve la sesión del agente y renueva su `ultima` si ya es vieja (`renovar_desde`);
        `None` si no está, venció o es de otro."""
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


Reloj = Callable[[], datetime]


def _ahora() -> datetime:
    return datetime.now(UTC)


class Sesiones:
    """Abre, resuelve, contamina y cierra sobre un `AlmacenSesiones`.

    No guarda nada en memoria: leer en cada petición es lo que impide que una copia dé por limpia
    una sesión que la base tiene contaminada (SPEC-0017 RF-03). El vencimiento usa la hora de pared
    (`reloj`), no un reloj monotónico: tiene que valer entre procesos y reinicios."""

    def __init__(
        self,
        almacen: AlmacenSesiones | None,
        ttl_s: float,
        reloj: Reloj = _ahora,
        max_por_agente: int = MAX_POR_AGENTE,
        max_total: int = MAX_TOTAL,
    ) -> None:
        self._almacen = almacen
        self.ttl, self.reloj = timedelta(seconds=ttl_s), reloj
        self.max_por_agente, self.max_total = max_por_agente, max_total
        # Avisos al retirar una sesión (cerrada o vencida): SPEC-0006 E11 cancela sus solicitudes
        # de aprobación. Así este módulo no importa el de aprobación (RF-03).
        self.al_retirar: list[Callable[[Sesion], None]] = []
        self._ultimo_barrido: datetime | None = None
        # El tope se cuenta en la base; el candado evita pasarlo con peticiones del mismo proceso.
        self._abriendo = asyncio.Lock()

    @property
    def almacen(self) -> AlmacenSesiones:
        """Sin almacén no hay sesiones: se niega como con la base caída (SPEC-0017 P-01)."""
        if self._almacen is None:
            raise ServicioNoDisponible("postgres")
        return self._almacen

    async def abrir(
        self,
        agente: str,
        acciones: frozenset[str] | None,
        hosts: tuple[str, ...] | None,
        version_mcp: str | None = None,
    ) -> Sesion:
        ahora = self.reloj()
        limite = ahora - self.ttl
        await self._barrer(ahora, limite)
        async with self._abriendo:
            del_agente, total = await self.almacen.contar(agente, limite)
            if total >= self.max_total or del_agente >= self.max_por_agente:
                raise DemasiadasSesiones
            nueva = Sesion(
                secrets.token_urlsafe(24),
                agente,
                False,
                acciones,
                hosts,
                creada=ahora,
                version_mcp=version_mcp,
            )
            return await self.almacen.crear(nueva, ahora)

    async def resolver(self, agente: str, id_sesion: str | None) -> Sesion:
        """Sin id, la implícita del agente. Con id, solo una explícita vigente del mismo agente."""
        ahora = self.reloj()
        limite = ahora - self.ttl
        await self._barrer(ahora, limite)
        if id_sesion is None:
            id_implicita = f"{PREFIJO_IMPLICITA}{agente}"
            sesion = await self.almacen.tocar(id_implicita, agente, ahora, limite)
            if sesion is None:
                self._avisar_si(await self.almacen.retirar_vencida(id_implicita, limite))
                # La implícita no tiene un id que el runtime guarde: si venció, empieza limpia.
                nueva = Sesion(id_implicita, agente, True, None, None, creada=ahora)
                sesion = await self.almacen.crear(nueva, ahora)
            return sesion
        if not _FORMA_ID.match(id_sesion):
            raise SesionDesconocida
        sesion = await self.almacen.tocar(id_sesion, agente, ahora, limite)
        if sesion is None:
            self._avisar_si(await self.almacen.retirar_vencida(id_sesion, limite))
            raise SesionDesconocida
        return sesion

    async def contaminar(self, sesion: Sesion, origen: str) -> bool:
        """True si la sesión estaba limpia en el almacén. La primera contaminación es la que se
        conserva; la `sesion` en mano refleja la marca para lo que queda de la petición.

        Si la sesión ya venía contaminada no hay nada que guardar y no se toca el almacén: una
        base que falla justo ahora no cambia lo que ya se sabe (SPEC-0017 D-02)."""
        if sesion.contaminacion is not None:
            return False
        ahora = self.reloj()
        estaba_limpia = await self.almacen.contaminar(sesion, origen, ahora)
        sesion.contaminacion = Contaminacion(origen, ahora)
        return estaba_limpia

    async def anotar(self, sesion: Sesion, senales: Mapping[str, int]) -> None:
        """Suma las señales de inyección vistas (regla → conteo)."""
        await self.almacen.anotar(sesion, senales)
        sesion.senales.update(senales)

    async def cerrar(self, id_sesion: str, agente: str | None = None) -> Sesion | None:
        """La sesión cerrada, o `None` si no había nada que cerrar. `agente`: solo cierra si es
        suya. Sin `agente` (administración) también la implícita."""
        implicita = id_sesion.startswith(PREFIJO_IMPLICITA)
        if (implicita and agente is not None) or (not implicita and not _FORMA_ID.match(id_sesion)):
            return None
        limite = self.reloj() - self.ttl
        cerrada = await self.almacen.cerrar(id_sesion, agente, limite)
        if cerrada is None:
            # Si venció, ya no existe para quien la pide; pero su retiro sí se avisa.
            self._avisar_si(await self.almacen.retirar_vencida(id_sesion, limite))
            return None
        self._avisar(cerrada)
        return cerrada

    async def activas(self) -> list[Sesion]:
        ahora = self.reloj()
        limite = ahora - self.ttl
        await self._barrer(ahora, limite)
        return await self.almacen.activas(limite)

    async def _barrer(self, ahora: datetime, limite: datetime) -> None:
        """Retira las vencidas y avisa, a lo más una vez por minuto. La primera vez en este proceso
        alcanza también a las que vencieron mientras estaba caído."""
        if self._ultimo_barrido is not None and ahora - self._ultimo_barrido < BARRIDO_CADA:
            return
        for sesion in await self.almacen.barrer(limite):
            self._avisar(sesion)
        self._ultimo_barrido = ahora

    def _avisar_si(self, sesion: Sesion | None) -> None:
        if sesion is not None:
            self._avisar(sesion)

    def _avisar(self, sesion: Sesion) -> None:
        for aviso in self.al_retirar:
            try:
                aviso(sesion)
            except Exception:  # un aviso que falla no impide cerrar ni vencer la sesión
                logger.exception("Falló un aviso al retirar una sesión")
