"""Doble del almacén de sesiones (SPEC-0017): mismo contrato que `AlmacenSesionesPostgres`.

Guarda filas y construye una `Sesion` nueva en cada lectura, como la base: así una prueba no ve una
marca que nunca se guardó solo porque el objeto en memoria se compartía. Las pruebas de integración
verifican el mismo contrato contra Postgres (`test_spec0017_almacen.py`).
"""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

from app.core.errores import ServicioNoDisponible
from app.inyeccion.almacen import clave
from app.inyeccion.sesiones import Contaminacion, Sesion, renovar_desde


class RelojFalso:
    """Hora de pared que solo avanza cuando la prueba lo pide."""

    def __init__(self) -> None:
        self.ahora = datetime(2030, 1, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.ahora

    def avanzar(self, segundos: float) -> None:
        self.ahora += timedelta(seconds=segundos)


@dataclass
class _Fila:
    sesion: Sesion  # sin contaminación ni señales: van aparte, como columnas
    origen: str | None
    desde: datetime | None
    senales: Counter[str] = field(default_factory=Counter)
    ultima: datetime = datetime.min


def _leer(fila: _Fila, id_sesion: str) -> Sesion:
    contaminacion = None if fila.desde is None else Contaminacion(fila.origen or "", fila.desde)
    return replace(
        fila.sesion, id=id_sesion, contaminacion=contaminacion, senales=Counter(fila.senales)
    )


class AlmacenSesionesMemoria:
    def __init__(self) -> None:
        self.filas: dict[bytes, _Fila] = {}
        self.caida = False  # True: como la base caída, todo lanza ServicioNoDisponible
        self.fallar_en: set[str] = set()  # nombres de métodos que lanzan, para probar D-02

    def _base(self, metodo: str) -> None:
        if self.caida or metodo in self.fallar_en:
            raise ServicioNoDisponible("postgres")

    async def tocar(
        self, id_sesion: str, agente: str, ahora: datetime, limite: datetime
    ) -> Sesion | None:
        self._base("tocar")
        fila = self.filas.get(clave(id_sesion))
        if fila is None or fila.sesion.agente != agente or fila.ultima < limite:
            return None
        if fila.ultima < renovar_desde(ahora, limite):
            fila.ultima = ahora
        return _leer(fila, id_sesion)

    async def crear(self, sesion: Sesion, ahora: datetime) -> Sesion:
        self._base("crear")
        existente = self.filas.get(clave(sesion.id))
        if existente is not None:
            existente.ultima = ahora
            return _leer(existente, sesion.id)
        contaminacion = sesion.contaminacion
        self.filas[clave(sesion.id)] = _Fila(
            replace(sesion, contaminacion=None, senales=Counter()),
            None if contaminacion is None else contaminacion.origen,
            None if contaminacion is None else contaminacion.desde,
            Counter(sesion.senales),
            ahora,
        )
        return _leer(self.filas[clave(sesion.id)], sesion.id)

    async def contaminar(self, sesion: Sesion, origen: str, ahora: datetime) -> bool:
        self._base("contaminar")
        fila = self.filas.get(clave(sesion.id))
        if fila is not None:
            if fila.desde is not None:
                return False
            fila.origen, fila.desde = origen, ahora
            return True
        if not sesion.implicita:
            return False
        self.filas[clave(sesion.id)] = _Fila(
            replace(sesion, contaminacion=None, senales=Counter(), version_mcp=None, acciones=None),
            origen,
            ahora,
            Counter(sesion.senales),
            ahora,
        )
        return True

    async def anotar(self, sesion: Sesion, senales: Mapping[str, int]) -> None:
        self._base("anotar")
        fila = self.filas.get(clave(sesion.id))
        if fila is not None and fila.sesion.huella == sesion.huella:
            fila.senales.update(senales)

    async def contar(self, agente: str, limite: datetime) -> tuple[int, int]:
        self._base("contar")
        vigentes = [f for f in self.filas.values() if not f.sesion.implicita and f.ultima >= limite]
        return sum(1 for f in vigentes if f.sesion.agente == agente), len(vigentes)

    async def cerrar(self, id_sesion: str, agente: str | None, limite: datetime) -> Sesion | None:
        self._base("cerrar")
        fila = self.filas.get(clave(id_sesion))
        if fila is None or fila.ultima < limite or (agente and fila.sesion.agente != agente):
            return None
        del self.filas[clave(id_sesion)]
        return _leer(fila, id_sesion)

    async def retirar_vencida(self, id_sesion: str, limite: datetime) -> Sesion | None:
        self._base("retirar_vencida")
        fila = self.filas.get(clave(id_sesion))
        if fila is None or fila.ultima >= limite:
            return None
        del self.filas[clave(id_sesion)]
        return _leer(fila, id_sesion)

    async def barrer(self, limite: datetime) -> list[Sesion]:
        self._base("barrer")
        vencidas = [(k, f) for k, f in self.filas.items() if f.ultima < limite]
        for k, _ in vencidas:
            del self.filas[k]
        return [_leer(f, f.sesion.corta) for _, f in vencidas]

    async def activas(self, limite: datetime) -> list[Sesion]:
        self._base("activas")
        vigentes = sorted(
            (f for f in self.filas.values() if f.ultima >= limite), key=lambda f: f.sesion.creada
        )
        return [_leer(f, f.sesion.corta) for f in vigentes]
