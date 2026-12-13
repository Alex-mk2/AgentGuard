"""Las sesiones de contención en Postgres (SPEC-0017).

La base es la única copia: no hay caché, así que ninguna copia en memoria puede dar por limpia una
sesión que la base tiene contaminada (RF-03). Se guarda el SHA-256 del id, nunca el id: es una
capacidad del runtime (RF-02). Si la base no responde, `ConexionPostgres` lanza
`ServicioNoDisponible` (`503`).
"""

import hashlib
import json
from collections import Counter
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from app.base import ConexionPostgres
from app.inyeccion.sesiones import Contaminacion, Sesion, renovar_desde

_COLUMNAS = (
    "huella, agente, implicita, corta, acciones, hosts, origen, contaminada_desde, senales,"
    " version_mcp, creada"
)
_RETURNING = f" RETURNING {_COLUMNAS}"


def clave(id_sesion: str) -> bytes:
    """Lo que se guarda en lugar del id."""
    return hashlib.sha256(id_sesion.encode("utf-8")).digest()


def _sesion(fila: dict[str, Any], id_sesion: str) -> Sesion:
    senales = fila["senales"]
    return Sesion(
        id=id_sesion,
        agente=fila["agente"],
        implicita=fila["implicita"],
        acciones=None if fila["acciones"] is None else frozenset(fila["acciones"]),
        hosts=None if fila["hosts"] is None else tuple(fila["hosts"]),
        creada=fila["creada"],
        contaminacion=None
        if fila["contaminada_desde"] is None
        else Contaminacion(fila["origen"], fila["contaminada_desde"]),
        senales=Counter(json.loads(senales) if isinstance(senales, str) else dict(senales)),
        version_mcp=fila["version_mcp"],
        huella=bytes(fila["huella"]),
    )


def _filas(resultado: str) -> int:
    """El número que cierra la etiqueta de un comando: `UPDATE 1`, `INSERT 0 1`."""
    return int(resultado.rsplit(" ", 1)[-1])


class AlmacenSesionesPostgres:
    def __init__(self, base: ConexionPostgres) -> None:
        self.base = base

    async def tocar(
        self, id_sesion: str, agente: str, ahora: datetime, limite: datetime
    ) -> Sesion | None:
        fila = await self.base.fetchrow(
            f"SELECT {_COLUMNAS}, ultima FROM sesiones_contencion"  # nosec B608
            " WHERE clave = $1 AND agente = $2 AND ultima >= $3",
            clave(id_sesion),
            agente,
            limite,
        )
        if fila is None:
            return None
        if fila["ultima"] < renovar_desde(ahora, limite):
            renovadas = await self.base.execute(
                "UPDATE sesiones_contencion SET ultima = $2 WHERE clave = $1 AND ultima >= $3",
                clave(id_sesion),
                ahora,
                limite,
            )
            if _filas(renovadas) == 0:
                return None  # la cerraron o venció entre la lectura y la renovación
        return _sesion(fila, id_sesion)

    async def crear(self, sesion: Sesion, ahora: datetime) -> Sesion:
        contaminacion = sesion.contaminacion
        fila = await self.base.fetchrow(
            f"INSERT INTO sesiones_contencion (clave, {_COLUMNAS}, ultima)"  # nosec B608
            " VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb, $11, $12, $13)"
            f" ON CONFLICT (clave) DO UPDATE SET ultima = EXCLUDED.ultima{_RETURNING}",
            clave(sesion.id),
            sesion.huella,
            sesion.agente,
            sesion.implicita,
            sesion.corta,
            None if sesion.acciones is None else sorted(sesion.acciones),
            None if sesion.hosts is None else list(sesion.hosts),
            None if contaminacion is None else contaminacion.origen,
            None if contaminacion is None else contaminacion.desde,
            json.dumps(dict(sesion.senales)),
            sesion.version_mcp,
            sesion.creada,
            ahora,
        )
        if fila is None:  # no pasa: el INSERT siempre devuelve la fila
            raise RuntimeError("la sesión no se guardó")
        return _sesion(fila, sesion.id)

    async def contaminar(self, sesion: Sesion, origen: str, ahora: datetime) -> bool:
        actualizadas = await self.base.execute(
            "UPDATE sesiones_contencion SET origen = $2, contaminada_desde = $3"
            " WHERE clave = $1 AND contaminada_desde IS NULL",
            clave(sesion.id),
            origen,
            ahora,
        )
        if _filas(actualizadas) == 1:
            return True
        if not sesion.implicita:
            return False  # ya estaba contaminada, o la cerraron durante la petición
        # La implícita no tiene quien la reabra: si ya no está, vuelve contaminada.
        nueva = await self.base.execute(
            f"INSERT INTO sesiones_contencion (clave, {_COLUMNAS}, ultima)"  # nosec B608
            " VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb, $11, $12, $13)"
            " ON CONFLICT (clave) DO NOTHING",
            clave(sesion.id),
            sesion.huella,
            sesion.agente,
            True,
            sesion.corta,
            None,
            None,
            origen,
            ahora,
            json.dumps(dict(sesion.senales)),
            None,
            sesion.creada,
            ahora,
        )
        return _filas(nueva) == 1

    async def anotar(self, sesion: Sesion, senales: Mapping[str, int]) -> None:
        if not senales:
            return
        await self.base.execute(
            "UPDATE sesiones_contencion SET senales = senales || COALESCE(("
            "  SELECT jsonb_object_agg(t.regla, COALESCE((senales ->> t.regla)::int, 0) + t.n)"
            "  FROM unnest($2::text[], $3::int[]) AS t(regla, n)), '{}'::jsonb)"
            # La huella distingue la implícita de ahora de la que se cerró (SPEC-0018 P-05).
            " WHERE clave = $1 AND huella = $4",
            clave(sesion.id),
            list(senales),
            list(senales.values()),
            sesion.huella,
        )

    async def contar(self, agente: str, limite: datetime) -> tuple[int, int]:
        fila = await self.base.fetchrow(
            "SELECT count(*) FILTER (WHERE agente = $1) AS del_agente, count(*) AS total"
            " FROM sesiones_contencion WHERE NOT implicita AND ultima >= $2",
            agente,
            limite,
        )
        if fila is None:  # no pasa: un agregado siempre devuelve una fila
            raise RuntimeError("el conteo no devolvió fila")
        return int(fila["del_agente"]), int(fila["total"])

    async def cerrar(self, id_sesion: str, agente: str | None, limite: datetime) -> Sesion | None:
        fila = await self.base.fetchrow(
            "DELETE FROM sesiones_contencion"  # nosec B608
            f" WHERE clave = $1 AND ($2::text IS NULL OR agente = $2) AND ultima >= $3{_RETURNING}",
            clave(id_sesion),
            agente,
            limite,
        )
        return None if fila is None else _sesion(fila, id_sesion)

    async def retirar_vencida(self, id_sesion: str, limite: datetime) -> Sesion | None:
        fila = await self.base.fetchrow(
            f"DELETE FROM sesiones_contencion WHERE clave = $1 AND ultima < $2{_RETURNING}",  # nosec B608
            clave(id_sesion),
            limite,
        )
        return None if fila is None else _sesion(fila, id_sesion)

    async def barrer(self, limite: datetime) -> list[Sesion]:
        filas = await self.base.fetch(
            f"DELETE FROM sesiones_contencion WHERE ultima < $1{_RETURNING}",  # nosec B608
            limite,
        )
        return [_sesion(fila, fila["corta"]) for fila in filas]

    async def activas(self, limite: datetime) -> list[Sesion]:
        filas = await self.base.fetch(
            f"SELECT {_COLUMNAS} FROM sesiones_contencion"  # nosec B608
            " WHERE ultima >= $1 ORDER BY creada, clave",
            limite,
        )
        return [_sesion(fila, fila["corta"]) for fila in filas]
