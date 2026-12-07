"""Autenticador WebAuthn falso para las pruebas (SPEC-0014 RF-06).

Genera su propia clave y arma lo mismo que devuelve un navegador: `clientDataJSON`,
`authenticatorData` y la firma sobre ambos. Cada campo se puede alterar para probar un rechazo.
"""

import base64
import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa

from app.firma import Asercion, DesafioRegistro, FirmaAprobacion, b64url, de_b64url, desafio

RP_ID = "localhost"
ORIGEN = "http://localhost:8000"  # el del dashboard: SPEC-0014
ORIGEN_PAGINA = "http://localhost:8002"  # el de la página de firma del broker: SPEC-0015
UP, UV = 0x01, 0x04

ClavePrivada = ec.EllipticCurvePrivateKey | ed25519.Ed25519PrivateKey | rsa.RSAPrivateKey


class Autenticador:
    def __init__(self, algoritmo: int = -7, usuario: str = "alex") -> None:
        self.algoritmo, self.usuario = algoritmo, usuario
        self.privada: ClavePrivada
        if algoritmo == -7:
            self.privada = ec.generate_private_key(ec.SECP256R1())
        elif algoritmo == -8:
            self.privada = ed25519.Ed25519PrivateKey.generate()
        else:
            self.privada = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.id = b64url(os.urandom(32))
        self.spki = self.privada.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )

    def credencial(self) -> dict[str, Any]:
        """La entrada de `APROBADORES_CONFIG` para esta passkey."""
        return {
            "id": self.id,
            "algoritmo": self.algoritmo,
            "clave_publica": base64.b64encode(self.spki).decode("ascii"),
        }

    def _firmar(self, datos: bytes) -> bytes:
        clave = self.privada
        if isinstance(clave, ec.EllipticCurvePrivateKey):
            return clave.sign(datos, ec.ECDSA(hashes.SHA256()))
        if isinstance(clave, ed25519.Ed25519PrivateKey):
            return clave.sign(datos)
        return clave.sign(datos, padding.PKCS1v15(), hashes.SHA256())

    def asercion(
        self,
        reto: bytes,
        *,
        tipo: str = "webauthn.get",
        origen: str = ORIGEN,
        rp_id: str = RP_ID,
        banderas: int = UP | UV,
        cross: bool | None = None,
        romper_firma: bool = False,
    ) -> dict[str, str]:
        cliente_datos: dict[str, Any] = {"type": tipo, "challenge": b64url(reto), "origin": origen}
        if cross is not None:
            cliente_datos["crossOrigin"] = cross
        cliente = json.dumps(cliente_datos).encode("utf-8")
        autenticador = (
            hashlib.sha256(rp_id.encode("ascii")).digest()
            + bytes([banderas])
            + (7).to_bytes(4, "big")
        )
        firma = self._firmar(autenticador + hashlib.sha256(cliente).digest())
        if romper_firma:
            firma = firma[:-1] + bytes([firma[-1] ^ 0x01])
        return {
            "credencial": self.id,
            "autenticador": b64url(autenticador),
            "cliente": b64url(cliente),
            "firma": b64url(firma),
        }

    def firmar_aprobacion(
        self,
        huella_accion: bytes,
        agente: str,
        solicitud: str,
        vence: datetime,
        **alterar: Any,
    ) -> FirmaAprobacion:
        reto = desafio(huella_accion, agente, solicitud, vence)
        return FirmaAprobacion(solicitud=solicitud, vence=vence, **self.asercion(reto, **alterar))

    def registro(
        self, reto: bytes, *, origen: str = ORIGEN, tipo: str = "webauthn.create"
    ) -> dict[str, Any]:
        """Lo que manda el dashboard al registrar (P-06): `clientDataJSON`, SPKI y algoritmo."""
        cliente = json.dumps({"type": tipo, "challenge": b64url(reto), "origin": origen})
        return {
            "id": self.id,
            "cliente": b64url(cliente.encode("utf-8")),
            "clave_publica": base64.b64encode(self.spki).decode("ascii"),
            "algoritmo": self.algoritmo,
        }

    # --- SPEC-0015: la página de firma del broker

    def firmar_en(self, desafio_b64: str, origen: str = ORIGEN_PAGINA, **alterar: Any) -> Asercion:
        """Lo que manda la página (o un dashboard que la imita) con el desafío de un anuncio."""
        return Asercion(**self.asercion(de_b64url(desafio_b64, 64), origen=origen, **alterar))

    def registro_en(
        self, reto: DesafioRegistro, origen: str = ORIGEN_PAGINA, tipo: str = "webauthn.create"
    ) -> dict[str, Any]:
        """Lo que manda la página al registrar: `PedidoRegistro`."""
        cliente = json.dumps({"type": tipo, "challenge": reto.desafio, "origin": origen})
        return {
            "id": reto.id,
            "credencial": self.id,
            "cliente": b64url(cliente.encode("utf-8")),
            "clave_publica": b64url(self.spki),
            "algoritmo": self.algoritmo,
        }


def configuracion(
    *autenticadores: Autenticador, rp_id: str = RP_ID, origenes: tuple[str, ...] = (ORIGEN,)
) -> dict[str, Any]:
    por_usuario: dict[str, list[dict[str, Any]]] = {}
    for autenticador in autenticadores:
        por_usuario.setdefault(autenticador.usuario, []).append(autenticador.credencial())
    return {
        "rp_id": rp_id,
        "origenes_pagina": list(origenes),
        "aprobadores": [
            {"usuario": usuario, "credenciales": credenciales}
            for usuario, credenciales in por_usuario.items()
        ],
    }


def escribir_configuracion(
    directorio: Path, *autenticadores: Autenticador, origenes: tuple[str, ...] = (ORIGEN,)
) -> Path:
    ruta = directorio / "aprobadores.json"
    ruta.write_text(json.dumps(configuracion(*autenticadores, origenes=origenes)), encoding="utf-8")
    return ruta
