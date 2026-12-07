"""Passkeys de los aprobadores (SPEC-0014 E5, P-06).

La persona registra su passkey desde el dashboard y la pantalla le muestra el bloque para pegar en
`APROBADORES_CONFIG` del broker. La copia de la base **no aprueba nada** por sí sola: sirve para
ofrecerla al firmar y para avisar a tiempo si una firma no va a pasar (P-04). La que cuenta es la
del archivo del broker, que este proceso no puede escribir.

El registro no depende del broker (el broker necesita la passkey en su archivo antes de informar
nada): se valida contra el origen del propio dashboard. Sin attestation: la confianza la pone quien
copia el bloque.
"""

import base64
import hashlib
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from app.base import ConexionPostgres
from app.firma import (
    MAX_CLIENTE,
    ClaveInvalida,
    FirmaNoVerifica,
    b64url,
    de_b64url,
    verificar_registro,
)

MAX_POR_USUARIO = 5
VIGENCIA_DESAFIO_S = 300.0
MAX_DESAFIOS = 1000
MAX_SPKI = 1024


@dataclass(frozen=True)
class Passkey:
    id: str
    usuario: str
    nombre: str
    algoritmo: int
    clave_publica: bytes  # SPKI DER
    creada: datetime

    def bloque(self) -> dict[str, Any]:
        """La entrada de `aprobadores` en `APROBADORES_CONFIG`, lista para pegar (E5)."""
        return {
            "usuario": self.usuario,
            "credenciales": [
                {
                    "id": self.id,
                    "algoritmo": self.algoritmo,
                    "clave_publica": base64.b64encode(self.clave_publica).decode("ascii"),
                }
            ],
        }

    def para_persona(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "nombre": self.nombre,
            "algoritmo": self.algoritmo,
            "creada": self.creada.isoformat(),
            "bloque": self.bloque(),
        }


class AlmacenPasskeys(Protocol):
    async def listar(self, usuario: str) -> list[Passkey]: ...

    async def obtener(self, usuario: str, id_passkey: str) -> Passkey | None: ...

    async def crear(self, passkey: Passkey, maximo: int) -> bool:
        """`False` si ya existe ese id o la persona llegó al tope."""
        ...

    async def borrar(self, usuario: str, id_passkey: str) -> bool: ...


def _passkey(fila: dict[str, Any]) -> Passkey:
    return Passkey(
        fila["id"],
        fila["usuario"],
        fila["nombre"],
        fila["algoritmo"],
        bytes(fila["clave_publica"]),
        fila["creada"],
    )


_COLUMNAS = "id, usuario, nombre, algoritmo, clave_publica, creada"


class AlmacenPasskeysPostgres:
    def __init__(self, base: ConexionPostgres) -> None:
        self.base = base

    async def listar(self, usuario: str) -> list[Passkey]:
        filas = await self.base.fetch(
            f"SELECT {_COLUMNAS} FROM passkeys WHERE usuario = $1 ORDER BY creada",  # nosec B608
            usuario,
        )
        return [_passkey(fila) for fila in filas]

    async def obtener(self, usuario: str, id_passkey: str) -> Passkey | None:
        fila = await self.base.fetchrow(
            f"SELECT {_COLUMNAS} FROM passkeys WHERE usuario = $1 AND id = $2",  # nosec B608
            usuario,
            id_passkey,
        )
        return None if fila is None else _passkey(fila)

    async def crear(self, passkey: Passkey, maximo: int) -> bool:
        # Una sola sentencia: el tope no se pasa con dos registros simultáneos de más de una
        # unidad (a lo sumo uno de más si compiten exactamente dos; se acepta).
        fila = await self.base.fetchrow(
            "INSERT INTO passkeys (id, usuario, nombre, algoritmo, clave_publica, creada)"
            " SELECT $1, $2, $3, $4, $5, $6"
            " WHERE (SELECT count(*) FROM passkeys WHERE usuario = $2) < $7"
            " ON CONFLICT (id) DO NOTHING RETURNING id",
            passkey.id,
            passkey.usuario,
            passkey.nombre,
            passkey.algoritmo,
            passkey.clave_publica,
            passkey.creada,
            maximo,
        )
        return fila is not None

    async def borrar(self, usuario: str, id_passkey: str) -> bool:
        fila = await self.base.fetchrow(
            "DELETE FROM passkeys WHERE usuario = $1 AND id = $2 RETURNING id",
            usuario,
            id_passkey,
        )
        return fila is not None


class RegistroInvalido(Exception):
    """El registro no vale. `tipo` para la respuesta; nunca lleva lo recibido."""

    def __init__(self, codigo: int, detalle: str, tipo: str) -> None:
        super().__init__(tipo)
        self.codigo, self.detalle, self.tipo = codigo, detalle, tipo


def _ahora() -> datetime:
    return datetime.now(UTC)


class Passkeys:
    """El servicio: desafíos de registro en memoria (un solo worker) y el almacén. También es
    `aprobacion.Claves`: la puerta le pregunta por las passkeys de quien decide."""

    def __init__(
        self,
        almacen: AlmacenPasskeys,
        reloj: Callable[[], datetime] = _ahora,
        monotono: Callable[[], float] = time.monotonic,
    ) -> None:
        self.almacen, self.reloj, self.monotono = almacen, reloj, monotono
        self._desafios: dict[str, tuple[bytes, float]] = {}

    # --- registro (E5)

    def desafio(self, usuario: str, nombre: str) -> dict[str, Any]:
        """Uno vigente por persona: pedir otro reemplaza al anterior."""
        ahora = self.monotono()
        self._desafios = {
            u: (d, hasta) for u, (d, hasta) in self._desafios.items() if hasta > ahora
        }
        if len(self._desafios) >= MAX_DESAFIOS and usuario not in self._desafios:
            raise RegistroInvalido(429, "Demasiados registros en curso", "saturado")
        reto = secrets.token_bytes(32)
        self._desafios[usuario] = (reto, ahora + VIGENCIA_DESAFIO_S)
        return {
            "desafio": b64url(reto),
            # El id de usuario de WebAuthn no debe revelar datos: un hash del usuario.
            "usuario_id": b64url(hashlib.sha256(f"agentguard:{usuario}".encode()).digest()),
            "usuario": usuario,
            "nombre": nombre,
        }

    async def registrar(
        self,
        usuario: str,
        origen: str,
        id_passkey: str,
        cliente: str,
        clave_publica: str,
        algoritmo: int,
        nombre: str,
    ) -> Passkey:
        guardado = self._desafios.pop(usuario, None)
        if guardado is None or guardado[1] <= self.monotono():
            raise RegistroInvalido(409, "El registro venció: vuelve a empezar", "desafio")
        try:
            spki = base64.b64decode(clave_publica, validate=True)
            datos_cliente = de_b64url(cliente, MAX_CLIENTE)
        except ValueError:
            raise RegistroInvalido(422, "El registro no tiene la forma esperada", "forma") from None
        if len(spki) > MAX_SPKI:
            raise RegistroInvalido(422, "La clave es demasiado larga", "clave")
        try:
            verificar_registro(spki, algoritmo, datos_cliente, guardado[0], frozenset({origen}))
        except FirmaNoVerifica as error:
            raise RegistroInvalido(
                422, "El registro no corresponde a este dashboard", f"registro_{error.motivo}"
            ) from None
        except ClaveInvalida:
            raise RegistroInvalido(422, "La clave no se puede usar", "clave") from None
        passkey = Passkey(id_passkey, usuario, nombre, algoritmo, spki, self.reloj())
        if not await self.almacen.crear(passkey, MAX_POR_USUARIO):
            raise RegistroInvalido(
                409, f"Esa passkey ya existe o llegaste al tope de {MAX_POR_USUARIO}", "tope"
            )
        return passkey

    async def listar(self, usuario: str) -> list[Passkey]:
        return await self.almacen.listar(usuario)

    async def borrar(self, usuario: str, id_passkey: str) -> bool:
        return await self.almacen.borrar(usuario, id_passkey)

    # --- aprobacion.Claves (SPEC-0014 P-04)

    async def obtener(self, usuario: str, credencial: str) -> tuple[int, bytes] | None:
        passkey = await self.almacen.obtener(usuario, credencial)
        return None if passkey is None else (passkey.algoritmo, passkey.clave_publica)

    async def ids(self, usuario: str) -> list[str]:
        return [p.id for p in await self.almacen.listar(usuario)]
