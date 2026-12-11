"""Contextos TLS del canal y de la página, que se renuevan sin reiniciar (SPEC-0016 P-02, P-03).

`ContextoRotativo.contexto` es un `SSLContext` fijo, el que se le da a httpx o a uvicorn. Cada
conexión nueva pasa por su `wrap_bio`, que delega en el contexto **vigente**. Como mucho cada
`CADA_S` se comparan los archivos; si cambiaron, se arma un contexto nuevo completo y solo se asigna
si carga y no está vencido. Si no, queda el anterior y el motivo va al log y a `error`. Las
conexiones abiertas terminan con el que tenían (E7).

OpenSSL acepta un certificado sin uso extendido, así que se exige de forma explícita al terminar el
handshake, antes de leer o escribir nada: `serverAuth` en `app` y `clientAuth` en el broker.

Los errores nombran la variable de entorno, nunca la ruta ni el contenido.
"""

import hashlib
import logging
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from cryptography import x509
from cryptography.x509.oid import ExtendedKeyUsageOID

logger = logging.getLogger("agentguard.pki")

# E7 pide 60 s como máximo.
CADA_S = 30.0
MAX_ARCHIVO = 64 * 1024

# `cliente`: `app` hacia el broker. `canal`: el broker, que exige certificado de cliente.
# `pagina`: la de firma, para un navegador (D-03).
Papel = Literal["cliente", "canal", "pagina"]

_USO_PROPIO = {
    "cliente": ExtendedKeyUsageOID.CLIENT_AUTH,
    "canal": ExtendedKeyUsageOID.SERVER_AUTH,
}


class ConfiguracionTlsInvalida(ValueError):
    """El mensaje nombra variables, nunca rutas ni contenido."""


@dataclass(frozen=True)
class ArchivoTls:
    variable: str
    ruta: Path

    def __repr__(self) -> str:
        return f"ArchivoTls({self.variable})"


@dataclass(frozen=True)
class _Cargado:
    contexto: ssl.SSLContext
    cert_vence: datetime
    cert_desde: datetime
    ca_vence: datetime | None


class ContextoRotativo:
    def __init__(
        self,
        papel: Papel,
        cert: ArchivoTls,
        clave: ArchivoTls,
        ca: ArchivoTls | None = None,
        reloj: Callable[[], float] = time.monotonic,
        ahora: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Lanza `ConfiguracionTlsInvalida` si los archivos no sirven. Uno vencido se carga y se
        informa: así la rotación lo arregla sin reiniciar, y el otro extremo lo rechaza igual."""
        if (ca is None) != (papel == "pagina"):
            raise ValueError("La CA va en `cliente` y `canal`, no en `pagina`")
        self.papel = papel
        self._cert, self._clave, self._ca = cert, clave, ca
        self._reloj, self._ahora = reloj, ahora
        self._huella = self._leer_huella()
        self._vigente = self._cargar()
        self._error_recarga: str | None = None
        self._revisado = reloj()
        protocolo = ssl.PROTOCOL_TLS_CLIENT if papel == "cliente" else ssl.PROTOCOL_TLS_SERVER
        self.contexto: ssl.SSLContext = _Delegado(protocolo)
        self.contexto.rotativo = self
        if self.error is not None:
            logger.error("TLS: %s", self.error)

    @property
    def cert_vence(self) -> datetime:
        self.revisar()
        return self._vigente.cert_vence

    @property
    def ca_vence(self) -> datetime | None:
        self.revisar()
        return self._vigente.ca_vence

    @property
    def error(self) -> str | None:
        """Por qué no se tomó el último cambio, o que lo vigente está fuera de plazo."""
        if self._error_recarga is not None:
            return self._error_recarga
        problema = self._fuera_de_plazo(self._vigente)
        return None if problema is None else f"{self._cert.variable}: {problema}"

    def actual(self) -> ssl.SSLContext:
        self.revisar()
        return self._vigente.contexto

    def revisar(self) -> None:
        if self._reloj() - self._revisado < CADA_S:
            return
        self._revisado = self._reloj()
        try:
            huella = self._leer_huella()
            if huella == self._huella:
                return
            nuevo = self._cargar()
            problema = self._fuera_de_plazo(nuevo)
            if problema is not None:
                raise ConfiguracionTlsInvalida(f"{self._cert.variable}: {problema}")
        except ConfiguracionTlsInvalida as error:
            if str(error) != self._error_recarga:
                logger.error("TLS: se mantiene el certificado anterior. %s", error)
            self._error_recarga = str(error)
            return
        self._huella, self._vigente, self._error_recarga = huella, nuevo, None
        logger.info("TLS: certificado renovado (%s)", self._cert.variable)

    def _fuera_de_plazo(self, cargado: _Cargado) -> str | None:
        ahora = self._ahora()
        if cargado.cert_vence <= ahora:
            return "el certificado venció"
        if cargado.cert_desde > ahora:
            return "el certificado todavía no es válido (¿reloj desfasado?)"
        if cargado.ca_vence is not None and cargado.ca_vence <= ahora:
            return "la CA venció"
        return None

    def _leer_huella(self) -> bytes:
        resumen = hashlib.sha256()
        for archivo in (self._cert, self._clave, self._ca):
            if archivo is not None:
                datos = _leer(archivo)
                resumen.update(len(datos).to_bytes(4, "big") + datos)
        return resumen.digest()

    def _cargar(self) -> _Cargado:
        try:
            certificado = x509.load_pem_x509_certificate(_leer(self._cert))
        except ValueError:
            raise ConfiguracionTlsInvalida(
                f"{self._cert.variable}: no es un certificado PEM"
            ) from None
        uso = _USO_PROPIO.get(self.papel)
        if uso is not None and not _tiene_uso(certificado, uso):
            nombre = "clientAuth" if self.papel == "cliente" else "serverAuth"
            raise ConfiguracionTlsInvalida(
                f"{self._cert.variable}: el certificado no tiene el uso {nombre}"
            )
        servidor = self.papel != "cliente"
        contexto = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if servidor else ssl.PROTOCOL_TLS_CLIENT)
        contexto.minimum_version = ssl.TLSVersion.TLSv1_2
        try:
            # Sin `password`, una clave cifrada la pediría por la terminal.
            contexto.load_cert_chain(self._cert.ruta, self._clave.ruta, password=lambda: b"")
        except (OSError, ssl.SSLError, ValueError):
            raise ConfiguracionTlsInvalida(
                f"{self._cert.variable} y {self._clave.variable}: no se pueden cargar juntos "
                "(¿la clave no corresponde o está cifrada?)"
            ) from None
        ca_vence = None
        if self._ca is not None:
            ca_vence = _cargar_ca(contexto, self._ca)
            contexto.verify_flags |= ssl.VERIFY_X509_STRICT
            if servidor:
                contexto.verify_mode = ssl.CERT_REQUIRED
            otro = ExtendedKeyUsageOID.CLIENT_AUTH if servidor else ExtendedKeyUsageOID.SERVER_AUTH
            contexto.sslobject_class = _exigir_uso(otro)
        return _Cargado(
            contexto,
            certificado.not_valid_after_utc,
            certificado.not_valid_before_utc,
            ca_vence,
        )

    def __repr__(self) -> str:
        return f"ContextoRotativo({self.papel})"


class _Delegado(ssl.SSLContext):
    """El contexto que ven httpx y uvicorn. Sin certificado ni CA propios: si algo se saltara
    `wrap_bio`, el handshake falla."""

    rotativo: ContextoRotativo

    def wrap_bio(
        self,
        incoming: ssl.MemoryBIO,
        outgoing: ssl.MemoryBIO,
        server_side: bool = False,
        server_hostname: str | bytes | None = None,
        session: ssl.SSLSession | None = None,
    ) -> ssl.SSLObject:
        return self.rotativo.actual().wrap_bio(
            incoming, outgoing, server_side, server_hostname, session
        )


def _leer(archivo: ArchivoTls) -> bytes:
    try:
        if not archivo.ruta.is_file():
            raise OSError
        with archivo.ruta.open("rb") as abierto:
            datos = abierto.read(MAX_ARCHIVO + 1)
    except OSError:
        raise ConfiguracionTlsInvalida(f"{archivo.variable}: no se pudo leer el archivo") from None
    if len(datos) > MAX_ARCHIVO:
        raise ConfiguracionTlsInvalida(f"{archivo.variable}: el archivo es demasiado grande")
    return datos


def _cargar_ca(contexto: ssl.SSLContext, archivo: ArchivoTls) -> datetime:
    """Carga **solo** estas CA (nunca las del sistema). Devuelve el vencimiento más cercano."""
    datos = _leer(archivo)
    try:
        certificados = x509.load_pem_x509_certificates(datos)
        contexto.load_verify_locations(cadata=datos.decode("ascii"))
    except (ValueError, ssl.SSLError):
        raise ConfiguracionTlsInvalida(f"{archivo.variable}: no es un PEM de CA") from None
    return min(certificado.not_valid_after_utc for certificado in certificados)


def _tiene_uso(certificado: x509.Certificate, uso: x509.ObjectIdentifier) -> bool:
    try:
        usos = certificado.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    except (x509.ExtensionNotFound, ValueError):
        return False
    return uso in usos


def _exigir_uso(uso: x509.ObjectIdentifier) -> type[ssl.SSLObject]:
    class ExigeUso(ssl.SSLObject):
        def do_handshake(self) -> None:
            super().do_handshake()
            der = self.getpeercert(binary_form=True)
            if der is None or not _tiene_uso(x509.load_der_x509_certificate(der), uso):
                raise ssl.SSLCertVerificationError("Certificado sin el uso exigido")

    return ExigeUso
