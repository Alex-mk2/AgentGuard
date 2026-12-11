"""La CA y los certificados del canal entre `app` y el broker (SPEC-0016 E4, RF-05, P-08).

```
DIR/ca/     ca.pem, ca.key          # la CA: no se monta en ningún contenedor (E3)
DIR/broker/ ca.pem, cert.pem, clave.pem
DIR/app/    ca.pem, cert.pem, clave.pem
```
La CA se crea solo si no existe; renovar la reutiliza. Un archivo nuevo nace `0600` (con `legible`,
los de `broker/` y `app/` quedan `0644`, para contenedores que corren con otro usuario; `ca.key`
nunca) y uno que ya
existe se sobrescribe **en el mismo archivo**: así la rotación se ve a través de un archivo montado
suelto (los *secrets* de compose), que no ve un reemplazo por renombrado. Los errores nombran la
opción, nunca el valor recibido.
"""

import ipaddress
import os
import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

DIAS_CA = 5 * 365
DIAS_POR_DEFECTO = 90
DIAS_MAXIMO = 397
MAX_NOMBRES = 20
# Margen para relojes que no coinciden del todo.
ATRASO = timedelta(minutes=5)

_ETIQUETA = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_DNS = re.compile(rf"^(?=.{{1,253}}$){_ETIQUETA}(?:\.{_ETIQUETA})*$")

Solo = Literal["servidor", "cliente"]


class ErrorEmision(ValueError):
    """No se emitió nada o quedó a medias. Sin rutas, nombres recibidos ni claves."""


def emitir(
    salida: Path,
    nombres: Sequence[str] = (),
    dias: int = DIAS_POR_DEFECTO,
    solo: Solo | None = None,
    ahora: datetime | None = None,
    legible: bool = False,
) -> list[str]:
    """Devuelve lo que emitió (`ca`, `broker`, `app`)."""
    if not 1 <= dias <= DIAS_MAXIMO:
        raise ErrorEmision(f"--dias debe estar entre 1 y {DIAS_MAXIMO}")
    con_servidor = solo != "cliente"
    alternativos = _alternativos(nombres) if con_servidor else []
    ahora = ahora or datetime.now(UTC)
    emitidos: list[str] = []
    try:
        ca, clave_ca, nueva = _ca(salida / "ca", ahora)
        if nueva:
            emitidos.append("ca")
        # Un certificado no vive más que quien lo firma.
        vence = min(ahora + timedelta(days=dias), ca.not_valid_after_utc)
        if con_servidor:
            _hoja(
                salida / "broker",
                nombres[0][:64],
                ca,
                clave_ca,
                ExtendedKeyUsageOID.SERVER_AUTH,
                alternativos,
                ahora,
                vence,
            )
            emitidos.append("broker")
        if solo != "servidor":
            _hoja(
                salida / "app",
                "agentguard-app",
                ca,
                clave_ca,
                ExtendedKeyUsageOID.CLIENT_AUTH,
                [],
                ahora,
                vence,
            )
            emitidos.append("app")
        if legible:
            for carpeta in {"broker", "app"} & set(emitidos):
                _abrir_lectura(salida / carpeta)
    except OSError as error:
        raise ErrorEmision(
            f"No se pudo escribir en --salida ({type(error).__name__}): revisa los permisos"
        ) from None
    return emitidos


def _abrir_lectura(carpeta: Path) -> None:
    """Quien protege estas claves es el directorio de destino, que debe ser de quien despliega."""
    carpeta.chmod(0o755)  # nosec B103 - los contenedores corren con otro usuario y deben entrar
    for nombre in ("ca.pem", "cert.pem", "clave.pem"):
        (carpeta / nombre).chmod(0o644)


def _alternativos(nombres: Sequence[str]) -> list[x509.GeneralName]:
    if not nombres:
        raise ErrorEmision("Falta --nombre: el host con el que `app` llamará al broker")
    if len(nombres) > MAX_NOMBRES:
        raise ErrorEmision(f"--nombre: como máximo {MAX_NOMBRES}")
    alternativos: list[x509.GeneralName] = []
    for numero, nombre in enumerate(nombres, start=1):
        try:
            alternativos.append(x509.IPAddress(ipaddress.ip_address(nombre)))
            continue
        except ValueError:
            pass
        # Una última etiqueta de solo dígitos es una IP mal escrita, no un nombre.
        if not _DNS.match(nombre) or nombre.rsplit(".", 1)[-1].isdigit():
            raise ErrorEmision(f"--nombre número {numero}: no es un nombre DNS ni una IP")
        alternativos.append(x509.DNSName(nombre.lower()))
    return alternativos


def _ca(
    carpeta: Path, ahora: datetime
) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey, bool]:
    ruta_cert, ruta_clave = carpeta / "ca.pem", carpeta / "ca.key"
    if ruta_cert.exists() or ruta_clave.exists():
        return (*_leer_ca(ruta_cert, ruta_clave, ahora), False)
    carpeta.mkdir(parents=True, exist_ok=True, mode=0o700)
    clave = ec.generate_private_key(ec.SECP256R1())
    nombre = _nombre("AgentGuard canal CA")
    certificado = (
        x509.CertificateBuilder()
        .subject_name(nombre)
        .issuer_name(nombre)
        .public_key(clave.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(ahora - ATRASO)
        .not_valid_after(ahora + timedelta(days=DIAS_CA))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(_usos_de_clave(firma_certificados=True), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(clave.public_key()), False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(clave.public_key()), False
        )
        .sign(clave, hashes.SHA256())
    )
    _escribir(ruta_clave, _pem_clave(clave))
    _escribir(ruta_cert, certificado.public_bytes(serialization.Encoding.PEM))
    return certificado, clave, True


def _leer_ca(
    ruta_cert: Path, ruta_clave: Path, ahora: datetime
) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
    try:
        certificado = x509.load_pem_x509_certificate(ruta_cert.read_bytes())
        clave = serialization.load_pem_private_key(ruta_clave.read_bytes(), password=None)
    except (OSError, ValueError, TypeError):
        raise ErrorEmision(
            "La CA de --salida/ca está incompleta o no se puede leer: no se reemplaza sola"
        ) from None
    if not isinstance(clave, ec.EllipticCurvePrivateKey):
        raise ErrorEmision("La CA de --salida/ca no es una clave EC")
    if clave.public_key() != certificado.public_key():
        raise ErrorEmision("La clave de --salida/ca no corresponde a su certificado")
    if certificado.not_valid_after_utc <= ahora:
        raise ErrorEmision("La CA de --salida/ca venció: bórrala para crear otra")
    return certificado, clave


def _hoja(
    carpeta: Path,
    comun: str,
    ca: x509.Certificate,
    clave_ca: ec.EllipticCurvePrivateKey,
    uso: x509.ObjectIdentifier,
    alternativos: list[x509.GeneralName],
    ahora: datetime,
    vence: datetime,
) -> None:
    clave = ec.generate_private_key(ec.SECP256R1())
    constructor = (
        x509.CertificateBuilder()
        .subject_name(_nombre(comun))
        .issuer_name(ca.subject)
        .public_key(clave.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(ahora - ATRASO)
        .not_valid_after(vence)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(_usos_de_clave(firma_certificados=False), critical=True)
        .add_extension(x509.ExtendedKeyUsage([uso]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(clave.public_key()), False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(clave_ca.public_key()), False
        )
    )
    if alternativos:
        constructor = constructor.add_extension(x509.SubjectAlternativeName(alternativos), False)
    certificado = constructor.sign(clave_ca, hashes.SHA256())
    carpeta.mkdir(parents=True, exist_ok=True)
    _escribir(carpeta / "ca.pem", ca.public_bytes(serialization.Encoding.PEM))
    _escribir(carpeta / "clave.pem", _pem_clave(clave))
    _escribir(carpeta / "cert.pem", certificado.public_bytes(serialization.Encoding.PEM))


def _nombre(comun: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, comun)])


def _usos_de_clave(*, firma_certificados: bool) -> x509.KeyUsage:
    return x509.KeyUsage(
        digital_signature=not firma_certificados,
        content_commitment=False,
        key_encipherment=False,
        data_encipherment=False,
        key_agreement=False,
        key_cert_sign=firma_certificados,
        crl_sign=firma_certificados,
        encipher_only=False,
        decipher_only=False,
    )


def _pem_clave(clave: ec.EllipticCurvePrivateKey) -> bytes:
    return clave.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def _escribir(ruta: Path, datos: bytes) -> None:
    """Sobre el mismo archivo si existe (conserva el inodo y los permisos); si no, nace `0600`."""
    banderas = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(ruta, banderas, 0o600), "wb") as archivo:
        archivo.write(datos)
