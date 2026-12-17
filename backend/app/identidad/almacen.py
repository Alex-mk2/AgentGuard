"""Dónde viven las cuentas y las sesiones (SPEC-0009 RF-01): PostgreSQL por `app.base`.

Las garantías las da cada sentencia, no el código que la llama:
- validar una sesión lee el rol y el estado actuales y renueva el uso, si cuenta como uso
  (SPEC-0025), en un solo `UPDATE` (E3);
- cambiar clave, rol o estado cierra las sesiones de esa cuenta en la misma sentencia (E15).
Si la base no responde, `ConexionPostgres` lanza `ServicioNoDisponible` (503, RF-02).
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, Protocol

from app.base import ConexionPostgres

Rol = Literal["lector", "aprobador"]
ROLES: tuple[Rol, ...] = ("lector", "aprobador")


@dataclass(frozen=True)
class Persona:
    """Lo que las rutas saben de quien llama. Nunca lleva la clave ni la sesión."""

    usuario: str
    nombre: str
    rol: Rol


@dataclass(frozen=True)
class Cuenta:
    usuario: str
    nombre: str
    rol: Rol
    clave: str  # el hash; nunca se imprime
    activa: bool

    def __repr__(self) -> str:  # RF-03: ni el hash en un repr
        return f"Cuenta(usuario={self.usuario!r}, rol={self.rol!r}, activa={self.activa})"


@dataclass(frozen=True)
class Vigencia:
    """E3: sin uso y desde el inicio."""

    sin_uso: timedelta = timedelta(minutes=30)
    maxima: timedelta = timedelta(hours=12)


class AlmacenPersonas(Protocol):
    async def cuenta(self, usuario: str) -> Cuenta | None: ...

    async def crear(self, cuenta: Cuenta, ahora: datetime) -> bool:
        """`False` si el usuario ya existe."""
        ...

    async def cambiar(
        self,
        usuario: str,
        ahora: datetime,
        *,
        clave: str | None = None,
        rol: Rol | None = None,
        activa: bool | None = None,
    ) -> bool:
        """`False` si no existe. Cierra todas sus sesiones (E15)."""
        ...

    async def listar(self) -> list[Cuenta]: ...

    async def abrir_sesion(
        self, id_sesion: bytes, usuario: str, ahora: datetime, vigencia: Vigencia
    ) -> None:
        """Guarda la sesión nueva y borra las vencidas de todos."""
        ...

    async def validar_sesion(
        self, id_sesion: bytes, ahora: datetime, vigencia: Vigencia, *, renovar: bool = True
    ) -> Persona | None:
        """La persona si la sesión sigue vigente y la cuenta activa; con `renovar`, anota el
        uso."""
        ...

    async def cerrar_sesion(self, id_sesion: bytes) -> None: ...


def _cuenta(fila: dict[str, Any]) -> Cuenta:
    return Cuenta(fila["usuario"], fila["nombre"], fila["rol"], fila["clave"], fila["activa"])


class AlmacenPostgres:
    def __init__(self, base: ConexionPostgres) -> None:
        self.base = base

    async def cuenta(self, usuario: str) -> Cuenta | None:
        fila = await self.base.fetchrow(
            "SELECT usuario, nombre, rol, clave, activa FROM personas WHERE usuario = $1", usuario
        )
        return None if fila is None else _cuenta(fila)

    async def crear(self, cuenta: Cuenta, ahora: datetime) -> bool:
        fila = await self.base.fetchrow(
            "INSERT INTO personas (usuario, nombre, rol, clave, activa, creada, cambiada)"
            " VALUES ($1, $2, $3, $4, $5, $6, $6) ON CONFLICT (usuario) DO NOTHING"
            " RETURNING usuario",
            cuenta.usuario,
            cuenta.nombre,
            cuenta.rol,
            cuenta.clave,
            cuenta.activa,
            ahora,
        )
        return fila is not None

    async def cambiar(
        self,
        usuario: str,
        ahora: datetime,
        *,
        clave: str | None = None,
        rol: Rol | None = None,
        activa: bool | None = None,
    ) -> bool:
        # Una sola sentencia: el cambio y el cierre de sesiones no pueden quedar a medias.
        fila = await self.base.fetchrow(
            "WITH cambiada AS ("
            " UPDATE personas SET clave = COALESCE($2, clave), rol = COALESCE($3, rol),"
            " activa = COALESCE($4, activa), cambiada = $5"
            " WHERE usuario = $1 RETURNING usuario),"
            " cerradas AS (DELETE FROM sesiones_personas"
            " WHERE usuario IN (SELECT usuario FROM cambiada))"
            " SELECT count(*) AS n FROM cambiada",
            usuario,
            clave,
            rol,
            activa,
            ahora,
        )
        return fila is not None and fila["n"] > 0

    async def listar(self) -> list[Cuenta]:
        filas = await self.base.fetch(
            "SELECT usuario, nombre, rol, clave, activa FROM personas ORDER BY usuario"
        )
        return [_cuenta(fila) for fila in filas]

    async def abrir_sesion(
        self, id_sesion: bytes, usuario: str, ahora: datetime, vigencia: Vigencia
    ) -> None:
        await self.base.execute(
            "DELETE FROM sesiones_personas"
            " WHERE usada <= $1::timestamptz - $2::interval"
            " OR creada <= $1::timestamptz - $3::interval",
            ahora,
            vigencia.sin_uso,
            vigencia.maxima,
        )
        await self.base.execute(
            "INSERT INTO sesiones_personas (id, usuario, creada, usada) VALUES ($1, $2, $3, $3)",
            id_sesion,
            usuario,
            ahora,
        )

    async def validar_sesion(
        self, id_sesion: bytes, ahora: datetime, vigencia: Vigencia, *, renovar: bool = True
    ) -> Persona | None:
        fila = await self.base.fetchrow(
            "UPDATE sesiones_personas s"
            " SET usada = CASE WHEN $5::boolean THEN $2::timestamptz ELSE s.usada END"
            " FROM personas p"
            " WHERE s.id = $1 AND p.usuario = s.usuario AND p.activa"
            " AND s.usada > $2::timestamptz - $3::interval"
            " AND s.creada > $2::timestamptz - $4::interval"
            " RETURNING p.usuario, p.nombre, p.rol",
            id_sesion,
            ahora,
            vigencia.sin_uso,
            vigencia.maxima,
            renovar,
        )
        return None if fila is None else Persona(fila["usuario"], fila["nombre"], fila["rol"])

    async def cerrar_sesion(self, id_sesion: bytes) -> None:
        await self.base.execute("DELETE FROM sesiones_personas WHERE id = $1", id_sesion)
