"""Registro de passkeys en la página del broker (SPEC-0015 H3, P-09).

La página no tiene sesión: la persona escribe su usuario del dashboard y un nombre, el navegador
crea la credencial y el broker verifica el registro con el origen de **su** página. Lo único que
devuelve es el bloque para `APROBADORES_CONFIG`, calculado por él: un proceso principal
comprometido ya no puede mostrar una clave ajena como «tu bloque». No guarda nada; la confianza la
sigue dando el operador al copiar el bloque (SPEC-0014 P-06).
"""

import base64
import hashlib
import secrets
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from app.firma.modelos import DesafioRegistro, PedidoRegistro
from app.firma.verificador import Verificador
from app.firma.webauthn import (
    ClaveInvalida,
    FirmaNoVerifica,
    b64url,
    de_b64url,
    verificar_registro,
)

VIGENCIA = timedelta(minutes=5)
MAX_PENDIENTES = 100
MAX_SPKI = 1024
MAX_CLIENTE = 4096

MotivoRegistro = Literal["config", "tope", "nombre", "desconocido", "origen", "registro"]
Reloj = Callable[[], datetime]


def _ahora() -> datetime:
    return datetime.now(UTC)


class RegistroRechazado(Exception):
    """El motivo va al log y a la página; nunca los datos recibidos."""

    def __init__(self, motivo: MotivoRegistro) -> None:
        super().__init__(motivo)
        self.motivo: MotivoRegistro = motivo


@dataclass(frozen=True)
class _Pendiente:
    usuario: str
    nombre: str
    reto: bytes
    vence: datetime


def usuario_id(usuario: str) -> str:
    """El `user.id` de WebAuthn: fijo por usuario (registrar de nuevo en el mismo autenticador
    reemplaza la passkey anterior) y sin datos personales legibles."""
    return b64url(hashlib.sha256(f"agentguard:{usuario}".encode()).digest()[:16])


def nombre_limpio(nombre: str) -> str | None:
    """Sin caracteres de control ni invisibles: el nombre se muestra al operador."""
    limpio = nombre.strip()
    if not limpio or any(unicodedata.category(c) in {"Cc", "Cf", "Zl", "Zp"} for c in limpio):
        return None
    return limpio


class Registro:
    def __init__(
        self, verificador: Verificador, reloj: Reloj = _ahora, maximo: int = MAX_PENDIENTES
    ) -> None:
        self.verificador, self.reloj, self.maximo = verificador, reloj, maximo
        self._pendientes: dict[str, _Pendiente] = {}

    def desafio(self, usuario: str, nombre: str) -> DesafioRegistro:
        aprobadores = self.verificador.aprobadores
        if aprobadores is None or self.verificador.error is not None:
            raise RegistroRechazado("config")
        limpio = nombre_limpio(nombre)
        if limpio is None:
            raise RegistroRechazado("nombre")
        ahora = self.reloj()
        self._purgar(ahora)
        if len(self._pendientes) >= self.maximo:
            raise RegistroRechazado("tope")
        id_registro, reto = secrets.token_urlsafe(24), secrets.token_bytes(32)
        self._pendientes[id_registro] = _Pendiente(usuario, limpio, reto, ahora + VIGENCIA)
        return DesafioRegistro(
            id=id_registro,
            desafio=b64url(reto),
            rp_id=aprobadores.rp_id,
            usuario=usuario,
            usuario_id=usuario_id(usuario),
            nombre=limpio,
        )

    def registrar(self, pedido: PedidoRegistro) -> dict[str, Any]:
        """El bloque de `aprobadores[]` para esta passkey. El desafío vale una sola vez: un
        intento fallido obliga a pedir otro."""
        aprobadores = self.verificador.aprobadores
        if aprobadores is None or self.verificador.error is not None:
            raise RegistroRechazado("config")
        self._purgar(self.reloj())
        pendiente = self._pendientes.pop(pedido.id, None)
        if pendiente is None:
            raise RegistroRechazado("desconocido")
        try:
            spki = de_b64url(pedido.clave_publica, MAX_SPKI)
            verificar_registro(
                spki,
                pedido.algoritmo,
                de_b64url(pedido.cliente, MAX_CLIENTE),
                pendiente.reto,
                aprobadores.origenes,
            )
        except FirmaNoVerifica as error:
            raise RegistroRechazado("origen" if error.motivo == "origen" else "registro") from None
        except (ClaveInvalida, ValueError):
            raise RegistroRechazado("registro") from None
        return {
            "usuario": pendiente.usuario,
            "credenciales": [
                {
                    "id": pedido.credencial,
                    "algoritmo": pedido.algoritmo,
                    "clave_publica": base64.b64encode(spki).decode("ascii"),
                    "nombre": pendiente.nombre,
                }
            ],
        }

    def _purgar(self, ahora: datetime) -> None:
        for id_registro in [i for i, p in self._pendientes.items() if p.vence < ahora]:
            del self._pendientes[id_registro]
