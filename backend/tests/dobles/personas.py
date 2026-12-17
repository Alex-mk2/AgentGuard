"""Doble del almacén de personas (SPEC-0009): mismo contrato que `AlmacenPostgres`, en memoria.

`test_spec0009_integracion.py` verifica el mismo contrato contra Postgres.
"""

from dataclasses import dataclass, replace
from datetime import datetime

from app.core.errores import ServicioNoDisponible
from app.identidad.almacen import Cuenta, Persona, Rol, Vigencia


@dataclass
class _Sesion:
    usuario: str
    creada: datetime
    usada: datetime


class AlmacenPersonasMemoria:
    def __init__(self) -> None:
        self.cuentas: dict[str, Cuenta] = {}
        self.sesiones: dict[bytes, _Sesion] = {}
        self.caida = False  # True: como la base caída
        self.consultas = 0  # cuántas veces se consultó la base (cookie con otra forma: 0)

    def _base(self) -> None:
        self.consultas += 1
        if self.caida:
            raise ServicioNoDisponible("postgres")

    async def cuenta(self, usuario: str) -> Cuenta | None:
        self._base()
        return self.cuentas.get(usuario)

    async def crear(self, cuenta: Cuenta, ahora: datetime) -> bool:
        self._base()
        if cuenta.usuario in self.cuentas:
            return False
        self.cuentas[cuenta.usuario] = cuenta
        return True

    async def cambiar(
        self,
        usuario: str,
        ahora: datetime,
        *,
        clave: str | None = None,
        rol: Rol | None = None,
        activa: bool | None = None,
    ) -> bool:
        self._base()
        actual = self.cuentas.get(usuario)
        if actual is None:
            return False
        self.cuentas[usuario] = replace(
            actual,
            clave=actual.clave if clave is None else clave,
            rol=actual.rol if rol is None else rol,
            activa=actual.activa if activa is None else activa,
        )
        self.sesiones = {k: v for k, v in self.sesiones.items() if v.usuario != usuario}
        return True

    async def listar(self) -> list[Cuenta]:
        self._base()
        return sorted(self.cuentas.values(), key=lambda c: c.usuario)

    async def abrir_sesion(
        self, id_sesion: bytes, usuario: str, ahora: datetime, vigencia: Vigencia
    ) -> None:
        self._base()
        self.sesiones = {
            k: v
            for k, v in self.sesiones.items()
            if v.usada > ahora - vigencia.sin_uso and v.creada > ahora - vigencia.maxima
        }
        self.sesiones[id_sesion] = _Sesion(usuario, ahora, ahora)

    async def validar_sesion(
        self, id_sesion: bytes, ahora: datetime, vigencia: Vigencia, *, renovar: bool = True
    ) -> Persona | None:
        self._base()
        sesion = self.sesiones.get(id_sesion)
        if sesion is None:
            return None
        cuenta = self.cuentas.get(sesion.usuario)
        vigente = (
            sesion.usada > ahora - vigencia.sin_uso and sesion.creada > ahora - vigencia.maxima
        )
        if cuenta is None or not cuenta.activa or not vigente:
            return None
        if renovar:
            sesion.usada = ahora
        return Persona(cuenta.usuario, cuenta.nombre, cuenta.rol)

    async def cerrar_sesion(self, id_sesion: bytes) -> None:
        self._base()
        self.sesiones.pop(id_sesion, None)
