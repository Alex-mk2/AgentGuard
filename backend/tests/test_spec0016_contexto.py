"""SPEC-0016 E1, E2, E7 y casos borde: los contextos TLS contra un servidor real en 127.0.0.1.

En todos los rechazos se comprueba además que la aplicación **no leyó nada** de la conexión."""

import shutil
import ssl
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.pki import CADA_S, ConfiguracionTlsInvalida, aviso_vencimiento
from tests.tls_util import (
    CLIENTE,
    SERVIDOR,
    Reloj,
    arbol,
    crudo,
    crudo_servidor,
    hoja,
    rotativo,
    servidor,
)


@pytest.fixture
def certs(tmp_path: Path) -> Path:
    return arbol(tmp_path / "certs")


async def test_spec0016_e1_e2_tls_mutuo(certs: Path) -> None:
    async with servidor(rotativo("canal", certs / "broker").contexto) as s:
        assert await s.pedir(rotativo("cliente", certs / "app").contexto) == 200
        assert await s.pedir(rotativo("cliente", certs / "app").contexto, "127.0.0.1") == 200
    assert len(s.leidas) == 2


@pytest.mark.parametrize(
    "caso", ["sin_certificado", "otra_ca", "vencido", "sin_uso", "uso_de_servidor"]
)
async def test_spec0016_e2_el_broker_rechaza_al_cliente(
    certs: Path, tmp_path: Path, caso: str
) -> None:
    ca = certs / "ca" / "ca.pem"
    if caso == "sin_certificado":
        par = None
    elif caso == "otra_ca":
        par = arbol(tmp_path / "otra") / "app"
    else:
        uso = {"vencido": CLIENTE, "sin_uso": None, "uso_de_servidor": SERVIDOR}[caso]
        par = hoja(tmp_path / caso, certs, uso, vencido=caso == "vencido")
    async with servidor(rotativo("canal", certs / "broker").contexto) as s:
        assert await s.pedir(crudo(ca, par)) is None
    assert s.leidas == []


@pytest.mark.parametrize("caso", ["otra_ca", "vencido", "sin_uso", "uso_de_cliente", "otro_nombre"])
async def test_spec0016_e1_app_rechaza_al_broker(certs: Path, tmp_path: Path, caso: str) -> None:
    if caso == "otra_ca":
        par = arbol(tmp_path / "otra") / "broker"
    else:
        uso = {"sin_uso": None, "uso_de_cliente": CLIENTE}.get(caso, SERVIDOR)
        nombres = ("otro",) if caso == "otro_nombre" else ("localhost",)
        par = hoja(tmp_path / caso, certs, uso, nombres, vencido=caso == "vencido")
    async with servidor(crudo_servidor(par)) as s:
        assert await s.pedir(rotativo("cliente", certs / "app").contexto) is None
    assert s.leidas == []


async def test_spec0016_rf02_no_confia_en_las_ca_del_sistema(certs: Path) -> None:
    contexto = rotativo("cliente", certs / "app").actual()
    assert contexto.cert_store_stats()["x509_ca"] == 1
    assert contexto.check_hostname and contexto.verify_mode == ssl.CERT_REQUIRED
    assert contexto.minimum_version == ssl.TLSVersion.TLSv1_2
    canal = rotativo("canal", certs / "broker").actual()
    assert canal.verify_mode == ssl.CERT_REQUIRED
    assert canal.minimum_version == ssl.TLSVersion.TLSv1_2


async def test_spec0016_d03_la_pagina_no_pide_certificado(certs: Path) -> None:
    async with servidor(rotativo("pagina", certs / "broker").contexto) as s:
        assert await s.pedir(crudo(certs / "ca" / "ca.pem")) == 200


def _copiar(origen: Path, destino: Path, *nombres: str) -> None:
    for nombre in nombres or ("ca.pem", "cert.pem", "clave.pem"):
        shutil.copyfile(origen / nombre, destino / nombre)


async def test_spec0016_e7_rota_sin_reiniciar(certs: Path) -> None:
    reloj = Reloj()
    canal = rotativo("canal", certs / "broker", reloj)
    vencia = canal.cert_vence
    async with servidor(canal.contexto) as s:
        cliente = rotativo("cliente", certs / "app").contexto
        assert await s.pedir(cliente) == 200
        arbol(certs, dias=30)
        reloj.t = CADA_S - 1
        assert canal.cert_vence == vencia  # todavía no toca revisar
        reloj.t = CADA_S
        assert await s.pedir(cliente) == 200
    assert canal.cert_vence < vencia and canal.error is None
    assert CADA_S <= 60


async def test_spec0016_e7_cambia_la_ca_en_vivo(certs: Path, tmp_path: Path) -> None:
    reloj = Reloj()
    canal = rotativo("canal", certs / "broker", reloj)
    cliente = rotativo("cliente", certs / "app", reloj)
    nueva = arbol(tmp_path / "nueva")
    async with servidor(canal.contexto) as s:
        _copiar(nueva / "broker", certs / "broker")
        reloj.t = CADA_S
        assert await s.pedir(cliente.contexto) is None  # `app` todavía con la CA vieja
        _copiar(nueva / "app", certs / "app")
        reloj.t = 2 * CADA_S
        assert await s.pedir(cliente.contexto) == 200


@pytest.mark.parametrize("caso", ["a_medio_escribir", "clave_ajena", "vencido", "borrado"])
async def test_spec0016_e7_un_cambio_invalido_no_reemplaza(
    certs: Path, tmp_path: Path, caso: str, caplog: pytest.LogCaptureFixture
) -> None:
    reloj = Reloj()
    canal = rotativo("canal", certs / "broker", reloj)
    vencia = canal.cert_vence
    cert = certs / "broker" / "cert.pem"
    if caso == "a_medio_escribir":
        cert.write_bytes(cert.read_bytes()[:100])
    elif caso == "clave_ajena":
        _copiar(certs / "app", certs / "broker", "clave.pem")
    elif caso == "vencido":
        par = hoja(tmp_path / "viejo", certs, SERVIDOR, vencido=True)
        _copiar(par, certs / "broker", "cert.pem", "clave.pem")
    else:
        cert.unlink()
    async with servidor(canal.contexto) as s:
        reloj.t = CADA_S
        assert await s.pedir(rotativo("cliente", certs / "app").contexto) == 200
    assert canal.cert_vence == vencia
    assert canal.error is not None and "BROKER_TLS_CERT" in canal.error
    assert str(tmp_path) not in canal.error + caplog.text


async def test_spec0016_e7_el_siguiente_cambio_bueno_limpia_el_error(certs: Path) -> None:
    reloj = Reloj()
    canal = rotativo("canal", certs / "broker", reloj)
    (certs / "broker" / "cert.pem").write_text("basura")
    reloj.t = CADA_S
    canal.revisar()
    assert canal.error is not None
    arbol(certs)
    reloj.t = 2 * CADA_S
    canal.revisar()
    assert canal.error is None


@pytest.mark.parametrize(
    ("caso", "variable"),
    [
        ("sin_cert", "SECRETOS_BROKER_CERT"),
        ("sin_ca", "SECRETOS_BROKER_CA"),
        ("ca_basura", "SECRETOS_BROKER_CA"),
        ("clave_ajena", "SECRETOS_BROKER_CLAVE"),
        ("clave_cifrada", "SECRETOS_BROKER_CLAVE"),
        ("el_del_broker", "clientAuth"),
        ("demasiado_grande", "SECRETOS_BROKER_CERT"),
    ],
)
def test_spec0016_carga_inicial_invalida(certs: Path, caso: str, variable: str) -> None:
    app = certs / "app"
    if caso == "sin_cert":
        (app / "cert.pem").unlink()
    elif caso == "sin_ca":
        (app / "ca.pem").unlink()
    elif caso == "ca_basura":
        (app / "ca.pem").write_text("no es un PEM")
    elif caso == "clave_ajena":
        _copiar(certs / "broker", app, "clave.pem")
    elif caso == "clave_cifrada":
        clave = serialization.load_pem_private_key((app / "clave.pem").read_bytes(), None)
        assert isinstance(clave, ec.EllipticCurvePrivateKey)
        (app / "clave.pem").write_bytes(
            clave.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.BestAvailableEncryption(b"frase"),
            )
        )
    elif caso == "el_del_broker":
        _copiar(certs / "broker", app)
    else:
        (app / "cert.pem").write_bytes(b"x" * 70_000)
    with pytest.raises(ConfiguracionTlsInvalida) as error:
        rotativo("cliente", app)
    assert variable in str(error.value) and str(certs) not in str(error.value)


def test_spec0016_un_vencido_al_arrancar_se_informa(certs: Path, tmp_path: Path) -> None:
    par = hoja(tmp_path / "viejo", certs, CLIENTE, vencido=True)
    contexto = rotativo("cliente", par)
    assert contexto.error is not None and "venció" in contexto.error
    assert str(tmp_path) not in contexto.error and str(tmp_path) not in repr(contexto)


def test_spec0016_e8_avisos_de_vencimiento() -> None:
    ahora = datetime(2026, 12, 10, tzinfo=UTC)
    que = "El certificado del broker"
    assert aviso_vencimiento(que, ahora + timedelta(days=15), ahora) is None
    pronto = aviso_vencimiento(que, ahora + timedelta(days=14), ahora)
    assert pronto is not None and "en 14 días" in pronto
    hoy = aviso_vencimiento(que, ahora + timedelta(hours=3), ahora)
    assert hoy is not None and "menos de un día" in hoy
    vencido = aviso_vencimiento(que, ahora, ahora)
    assert vencido is not None and "venció" in vencido
