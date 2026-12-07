"""Doble del almacén de passkeys (SPEC-0014): mismo contrato que `AlmacenPasskeysPostgres`.

`test_spec0014_integracion.py` verifica el mismo contrato contra Postgres.
"""

from app.core.errores import ServicioNoDisponible
from app.identidad import Passkey


class AlmacenPasskeysMemoria:
    def __init__(self) -> None:
        self.filas: dict[str, Passkey] = {}
        self.caida = False

    def _base(self) -> None:
        if self.caida:
            raise ServicioNoDisponible("postgres")

    async def listar(self, usuario: str) -> list[Passkey]:
        self._base()
        return sorted(
            (p for p in self.filas.values() if p.usuario == usuario), key=lambda p: p.creada
        )

    async def obtener(self, usuario: str, id_passkey: str) -> Passkey | None:
        self._base()
        passkey = self.filas.get(id_passkey)
        return passkey if passkey is not None and passkey.usuario == usuario else None

    async def crear(self, passkey: Passkey, maximo: int) -> bool:
        self._base()
        propias = sum(1 for p in self.filas.values() if p.usuario == passkey.usuario)
        if passkey.id in self.filas or propias >= maximo:
            return False
        self.filas[passkey.id] = passkey
        return True

    async def borrar(self, usuario: str, id_passkey: str) -> bool:
        self._base()
        passkey = self.filas.get(id_passkey)
        if passkey is None or passkey.usuario != usuario:
            return False
        del self.filas[id_passkey]
        return True
