"""SPEC-0016: certificados de prueba y un servidor TLS en 127.0.0.1. Nada sale del equipo."""

import asyncio
import ssl
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from app.pki import ArchivoTls, ContextoRotativo, emitir

SERVIDOR = ExtendedKeyUsageOID.SERVER_AUTH
CLIENTE = ExtendedKeyUsageOID.CLIENT_AUTH


class Reloj:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def arbol(destino: Path, dias: int = 90) -> Path:
    """CA, broker (para `localhost` y `127.0.0.1`) y app, con el comando de verdad."""
    emitir(destino, ["localhost", "127.0.0.1"], dias)
    return destino


def hoja(
    destino: Path,
    ca: Path,
    uso: x509.ObjectIdentifier | None,
    nombres: tuple[str, ...] = ("localhost",),
    vencido: bool = False,
) -> Path:
    """Un par firmado por la CA de `ca` (un árbol) con lo que `emitir` no haría."""
    emisor = x509.load_pem_x509_certificate((ca / "ca" / "ca.pem").read_bytes())
    clave_ca = serialization.load_pem_private_key((ca / "ca" / "ca.key").read_bytes(), None)
    assert isinstance(clave_ca, ec.EllipticCurvePrivateKey)
    clave = ec.generate_private_key(ec.SECP256R1())
    ahora = datetime.now(UTC)
    constructor = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "prueba")]))
        .issuer_name(emisor.subject)
        .public_key(clave.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(ahora - timedelta(days=10))
        .not_valid_after(ahora + timedelta(days=-1 if vencido else 1))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(clave.public_key()), False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(clave_ca.public_key()), False
        )
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in nombres]), False)
    )
    if uso is not None:
        constructor = constructor.add_extension(x509.ExtendedKeyUsage([uso]), False)
    certificado = constructor.sign(clave_ca, hashes.SHA256())
    destino.mkdir(parents=True, exist_ok=True)
    (destino / "ca.pem").write_bytes(emisor.public_bytes(serialization.Encoding.PEM))
    (destino / "cert.pem").write_bytes(certificado.public_bytes(serialization.Encoding.PEM))
    (destino / "clave.pem").write_bytes(
        clave.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return destino


def rotativo(papel: str, carpeta: Path, reloj: Reloj | None = None) -> ContextoRotativo:
    variables = {
        "cliente": ("SECRETOS_BROKER_CERT", "SECRETOS_BROKER_CLAVE", "SECRETOS_BROKER_CA"),
        "canal": ("BROKER_TLS_CERT", "BROKER_TLS_CLAVE", "BROKER_TLS_CA_CLIENTES"),
        "pagina": ("FIRMA_TLS_CERT", "FIRMA_TLS_CLAVE", ""),
    }[papel]
    return ContextoRotativo(
        papel,  # type: ignore[arg-type]
        ArchivoTls(variables[0], carpeta / "cert.pem"),
        ArchivoTls(variables[1], carpeta / "clave.pem"),
        None if papel == "pagina" else ArchivoTls(variables[2], carpeta / "ca.pem"),
        reloj=reloj or time.monotonic,
    )


def crudo(ca: Path, par: Path | None = None) -> ssl.SSLContext:
    """Un cliente sin las comprobaciones de AgentGuard: confía en `ca` y presenta `par`, si hay."""
    contexto = ssl.create_default_context(cafile=ca)
    if par is not None:
        contexto.load_cert_chain(par / "cert.pem", par / "clave.pem")
    return contexto


def crudo_servidor(par: Path) -> ssl.SSLContext:
    contexto = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    contexto.load_cert_chain(par / "cert.pem", par / "clave.pem")
    return contexto


@dataclass
class Servidor:
    puerto: int
    leidas: list[bytes] = field(default_factory=list)
    """Lo que llegó a leer la aplicación: vacío si el handshake se cortó."""

    def url(self, host: str = "localhost") -> str:
        return f"https://{host}:{self.puerto}/"

    async def pedir(self, contexto: ssl.SSLContext, host: str = "localhost") -> int | None:
        """El código HTTP, o `None` si no hubo respuesta."""
        try:
            async with httpx.AsyncClient(verify=contexto, trust_env=False, timeout=5) as cliente:
                return (await cliente.get(self.url(host))).status_code
        except httpx.HTTPError:
            return None


@asynccontextmanager
async def servidor(contexto: ssl.SSLContext) -> AsyncIterator[Servidor]:
    estado = Servidor(0)

    async def atender(lector: asyncio.StreamReader, escritor: asyncio.StreamWriter) -> None:
        try:
            if datos := await lector.read(4096):
                estado.leidas.append(datos)
                escritor.write(
                    b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok"
                )
                await escritor.drain()
        except OSError:
            pass
        finally:
            escritor.close()

    activo = await asyncio.start_server(atender, "127.0.0.1", 0, ssl=contexto)
    estado.puerto = activo.sockets[0].getsockname()[1]
    try:
        yield estado
    finally:
        activo.close()
