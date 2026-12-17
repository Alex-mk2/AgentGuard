"""Ingreso y sesiones de las personas (SPEC-0009 H1, H5).

- **scrypt fuera del event loop** (`to_thread`), a lo sumo `MAX_CALCULOS` a la vez: una ráfaga de
  ingresos no frena el resto de la API ni agota la memoria.
- **Mismo trabajo exista o no el usuario**: sin cuenta se verifica contra un hash de relleno (E1).
- **Límites de E17 en memoria**: ventanas deslizantes por usuario y por IP. Cuentan solo los
  fallos; un ingreso correcto limpia los del usuario.
"""

import asyncio
import hashlib
import logging
import math
import re
import secrets
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.identidad import claves
from app.identidad.almacen import AlmacenPersonas, Persona, Vigencia

logger = logging.getLogger("agentguard.identidad")

MAX_CALCULOS = 4
FORMA_COOKIE = re.compile(r"^[A-Za-z0-9_-]{43}$")  # secrets.token_urlsafe(32)


def huella_sesion(cookie: str) -> bytes:
    """La base guarda solo esto (E2): quien lea la tabla no puede usar las sesiones."""
    return hashlib.sha256(cookie.encode("ascii")).digest()


def _ahora() -> datetime:
    return datetime.now(UTC)


class CredencialesInvalidas(Exception):
    """E1: el mismo para usuario inexistente, cuenta inactiva o clave errónea."""


class Bloqueado(Exception):
    """E17: `429` con `Retry-After`."""

    def __init__(self, segundos: float) -> None:
        super().__init__("bloqueado")
        self.segundos = max(1, math.ceil(segundos))


@dataclass
class _Contador:
    fallos: deque[float] = field(default_factory=deque)
    hasta: float = 0.0


@dataclass(frozen=True)
class Limites:
    fallos_usuario: int = 5
    fallos_ip: int = 20
    ventana_s: float = 15 * 60
    bloqueo_s: float = 15 * 60
    max_claves: int = 10_000


class Intentos:
    """Ventana deslizante de fallos por clave (usuario o IP)."""

    def __init__(self, maximo: int, limites: Limites, reloj: Callable[[], float]) -> None:
        self.maximo, self.limites, self.reloj = maximo, limites, reloj
        self.contadores: dict[str, _Contador] = {}

    def espera(self, clave: str) -> float:
        """Segundos de bloqueo que quedan; 0 si puede intentar."""
        contador = self.contadores.get(clave)
        return 0.0 if contador is None else max(0.0, contador.hasta - self.reloj())

    def fallo(self, clave: str) -> None:
        ahora = self.reloj()
        contador = self.contadores.get(clave)
        if contador is None:
            self._podar(ahora)
            contador = self.contadores[clave] = _Contador()
        contador.fallos.append(ahora)
        while contador.fallos and contador.fallos[0] <= ahora - self.limites.ventana_s:
            contador.fallos.popleft()
        if len(contador.fallos) >= self.maximo:
            contador.hasta = ahora + self.limites.bloqueo_s
            contador.fallos.clear()

    def limpiar(self, clave: str) -> None:
        self.contadores.pop(clave, None)

    def _podar(self, ahora: float) -> None:
        """Acota la memoria: un atacante con muchas claves no la hace crecer sin fin. Se sueltan
        primero las que ya no cuentan nada y nunca un bloqueo vigente mientras haya otra."""
        if len(self.contadores) < self.limites.max_claves:
            return
        for clave, contador in list(self.contadores.items()):
            vigentes = [f for f in contador.fallos if f > ahora - self.limites.ventana_s]
            if not vigentes and contador.hasta <= ahora:
                del self.contadores[clave]
        while len(self.contadores) >= self.limites.max_claves:
            libre = next(
                (c for c, v in self.contadores.items() if v.hasta <= ahora),
                next(iter(self.contadores)),
            )
            del self.contadores[libre]


class Identidad:
    def __init__(
        self,
        almacen: AlmacenPersonas,
        *,
        reloj: Callable[[], datetime] = _ahora,
        monotono: Callable[[], float] = time.monotonic,
        parametros: claves.Parametros = claves.PARAMETROS,
        vigencia: Vigencia | None = None,
        limites: Limites | None = None,
    ) -> None:
        self.almacen = almacen
        self.reloj = reloj
        self.parametros = parametros
        self.vigencia = vigencia or Vigencia()
        self.limites = limites or Limites()
        self.por_usuario = Intentos(self.limites.fallos_usuario, self.limites, monotono)
        self.por_ip = Intentos(self.limites.fallos_ip, self.limites, monotono)
        self._calculos = asyncio.Semaphore(MAX_CALCULOS)
        self._relleno: str | None = None

    async def _verificar(self, clave: str, guardado: str | None) -> bool:
        async with self._calculos:
            if guardado is None:
                if self._relleno is None:
                    self._relleno = await asyncio.to_thread(claves.relleno, self.parametros)
                guardado = self._relleno
                await asyncio.to_thread(claves.verificar, clave, guardado)
                return False
            return await asyncio.to_thread(claves.verificar, clave, guardado)

    async def ingresar(self, usuario: str, clave: str, ip: str) -> str:
        """El valor de la cookie nueva. Lanza `Bloqueado` o `CredencialesInvalidas`."""
        espera = max(self.por_usuario.espera(usuario), self.por_ip.espera(ip))
        if espera > 0:
            # SPEC-0023: sin usuario en el historial. Aquí puede venir cualquier cosa escrita
            # en ese campo, incluida una clave, y allí se guardaría por meses.
            logger.warning(
                "identidad usuario=%s resultado=ingreso-bloqueado",
                _seguro(usuario),
                extra={"auditoria": {"resultado": "ingreso-bloqueado"}},
            )
            raise Bloqueado(espera)
        valido = claves.problema_usuario(usuario) is None
        cuenta = await self.almacen.cuenta(usuario) if valido else None
        guardado = cuenta.clave if cuenta is not None and cuenta.activa else None
        if not await self._verificar(clave, guardado) or cuenta is None:
            if valido:  # un usuario imposible no ocupa memoria: solo cuenta para la IP
                self.por_usuario.fallo(usuario)
            self.por_ip.fallo(ip)
            # Solo el de una cuenta que existe: si alguien escribió su clave en el campo del
            # usuario, no queda en el log.
            nombre = usuario if cuenta is not None else "-"
            logger.warning(
                "identidad usuario=%s resultado=ingreso-fallido",
                nombre,
                extra={"auditoria": {"resultado": "ingreso-fallido", "persona": nombre}},
            )
            raise CredencialesInvalidas
        self.por_usuario.limpiar(usuario)
        cookie = secrets.token_urlsafe(32)
        await self.almacen.abrir_sesion(huella_sesion(cookie), usuario, self.reloj(), self.vigencia)
        logger.info(
            "identidad usuario=%s resultado=ingreso",
            usuario,
            extra={"auditoria": {"resultado": "ingreso", "persona": usuario}},
        )
        return cookie

    async def persona(self, cookie: str | None, *, renovar: bool = True) -> Persona | None:
        """Una cookie con otra forma no llega a la base. Con `renovar=False` la consulta no
        cuenta como uso (SPEC-0025 E14)."""
        if cookie is None or not FORMA_COOKIE.match(cookie):
            return None
        return await self.almacen.validar_sesion(
            huella_sesion(cookie), self.reloj(), self.vigencia, renovar=renovar
        )

    async def salir(self, cookie: str | None) -> None:
        if cookie is not None and FORMA_COOKIE.match(cookie):
            await self.almacen.cerrar_sesion(huella_sesion(cookie))

    async def hay_cuentas(self) -> bool:
        return any(cuenta.activa for cuenta in await self.almacen.listar())


def _seguro(usuario: str) -> str:
    """Lo que escribió quien intenta entrar va al log solo si tiene la forma de un usuario."""
    return usuario if claves.problema_usuario(usuario) is None else "-"
