"""Verificación WebAuthn mínima (SPEC-0014 RF-04, P-06): aserciones y registros sin attestation.

Determinista y sin red. La confianza en una clave no la da el registro sino el archivo del broker
(`APROBADORES_CONFIG`); aquí solo se comprueba que lo firmado corresponde a lo esperado.

Una aserción vale si:
- `clientDataJSON` es de tipo `webauthn.get`, trae el desafío esperado, un origen permitido y no
  viene de un iframe ajeno (`crossOrigin`);
- `authenticatorData` es para el `rp_id` esperado (su SHA-256) con la persona presente (UP) y
  verificada (UV);
- la firma sobre `authenticatorData ‖ SHA-256(clientDataJSON)` verifica con la clave pública.
"""

import base64
import binascii
import hashlib
import hmac
import json
import re
from typing import Any, Literal

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa

Algoritmo = Literal[-7, -8, -257]
ALGORITMOS: dict[int, str] = {-7: "ES256", -8: "EdDSA", -257: "RS256"}
ClavePublica = ec.EllipticCurvePublicKey | ed25519.Ed25519PublicKey | rsa.RSAPublicKey

B64URL = r"^[A-Za-z0-9_-]+$"
_B64URL = re.compile(B64URL)
MAX_CLIENTE = 4096  # bytes de clientDataJSON
MAX_AUTENTICADOR = 1024  # bytes de authenticatorData en una aserción
MIN_RSA = 2048

_UP, _UV = 0x01, 0x04
Motivo = Literal["firma", "desafio", "origen"]


class FirmaNoVerifica(Exception):
    """La aserción no vale. `motivo`: `desafio` (firmó otra cosa), `origen` (se firmó en otra
    página: SPEC-0015 P-04) o `firma` (todo lo demás). Nunca lleva los datos recibidos."""

    def __init__(self, motivo: Motivo) -> None:
        super().__init__(motivo)
        self.motivo: Motivo = motivo


class ClaveInvalida(ValueError):
    """La clave pública no se puede leer o no calza con el algoritmo declarado."""


def b64url(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).rstrip(b"=").decode("ascii")


def de_b64url(texto: str, maximo: int) -> bytes:
    """Decodifica base64url sin relleno, con tope de bytes. Lanza `ValueError` sin el valor."""
    if len(texto) > (maximo * 4 + 2) // 3 or not _B64URL.match(texto):
        raise ValueError("base64url inválido o demasiado largo")
    try:
        return base64.urlsafe_b64decode(texto + "=" * (-len(texto) % 4))
    except (binascii.Error, ValueError):
        raise ValueError("base64url inválido") from None


def cargar_clave(spki: bytes, algoritmo: int) -> ClavePublica:
    """SPKI en DER (lo que entrega `getPublicKey()`), comprobando que calce con el algoritmo."""
    try:
        clave = serialization.load_der_public_key(spki)
    except (ValueError, UnsupportedAlgorithm):
        raise ClaveInvalida("la clave pública no se puede leer") from None
    if algoritmo == -7:
        if isinstance(clave, ec.EllipticCurvePublicKey) and isinstance(clave.curve, ec.SECP256R1):
            return clave
    elif algoritmo == -8:
        if isinstance(clave, ed25519.Ed25519PublicKey):
            return clave
    elif algoritmo == -257:
        if isinstance(clave, rsa.RSAPublicKey) and clave.key_size >= MIN_RSA:
            return clave
    else:
        raise ClaveInvalida("algoritmo no admitido")
    raise ClaveInvalida(f"la clave no calza con {ALGORITMOS[algoritmo]}")


def _datos_cliente(cliente: bytes) -> dict[str, Any]:
    if len(cliente) > MAX_CLIENTE:
        raise FirmaNoVerifica("firma")
    try:
        datos = json.loads(cliente.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise FirmaNoVerifica("firma") from None
    if not isinstance(datos, dict):
        raise FirmaNoVerifica("firma")
    return datos


def _revisar_cliente(
    datos: dict[str, Any], tipo: str, desafio: bytes, origenes: frozenset[str]
) -> None:
    if datos.get("type") != tipo or datos.get("crossOrigin") is True:
        raise FirmaNoVerifica("firma")
    if datos.get("origin") not in origenes:
        raise FirmaNoVerifica("origen")
    recibido = datos.get("challenge")
    if not isinstance(recibido, str) or not hmac.compare_digest(
        recibido.encode("ascii", "replace"), b64url(desafio).encode("ascii")
    ):
        raise FirmaNoVerifica("desafio")


def verificar_asercion(
    clave: ClavePublica,
    algoritmo: int,
    autenticador: bytes,
    cliente: bytes,
    firma: bytes,
    desafio: bytes,
    rp_id: str,
    origenes: frozenset[str],
) -> None:
    """Vuelve solo si la aserción vale para este desafío. Si no, lanza `FirmaNoVerifica`."""
    _revisar_cliente(_datos_cliente(cliente), "webauthn.get", desafio, origenes)
    if not 37 <= len(autenticador) <= MAX_AUTENTICADOR:
        raise FirmaNoVerifica("firma")
    esperado = hashlib.sha256(rp_id.encode("ascii")).digest()
    if not hmac.compare_digest(autenticador[:32], esperado):
        raise FirmaNoVerifica("firma")
    banderas = autenticador[32]
    if not banderas & _UP or not banderas & _UV:
        raise FirmaNoVerifica("firma")
    firmado = autenticador + hashlib.sha256(cliente).digest()
    try:
        if isinstance(clave, ec.EllipticCurvePublicKey) and algoritmo == -7:
            clave.verify(firma, firmado, ec.ECDSA(hashes.SHA256()))
        elif isinstance(clave, ed25519.Ed25519PublicKey) and algoritmo == -8:
            clave.verify(firma, firmado)
        elif isinstance(clave, rsa.RSAPublicKey) and algoritmo == -257:
            clave.verify(firma, firmado, padding.PKCS1v15(), hashes.SHA256())
        else:
            raise FirmaNoVerifica("firma")
    except (InvalidSignature, ValueError):
        raise FirmaNoVerifica("firma") from None


def verificar_registro(
    spki: bytes, algoritmo: int, cliente: bytes, desafio: bytes, origenes: frozenset[str]
) -> ClavePublica:
    """El registro de una passkey (P-06): el `clientDataJSON` de `webauthn.create` con el desafío
    y un origen permitido, y una clave legible que calce con el algoritmo. Sin attestation."""
    _revisar_cliente(_datos_cliente(cliente), "webauthn.create", desafio, origenes)
    return cargar_clave(spki, algoritmo)
