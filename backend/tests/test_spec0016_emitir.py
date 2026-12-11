"""SPEC-0016 E4, E5 y RF-05: el comando que emite la CA y los certificados del canal."""

import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID

from app.pki import ErrorEmision, emitir
from app.pki.__main__ import main

POSIX = os.name == "posix"


def _cert(ruta: Path) -> x509.Certificate:
    return x509.load_pem_x509_certificate(ruta.read_bytes())


def _usos(ruta: Path) -> list[x509.ObjectIdentifier]:
    return list(_cert(ruta).extensions.get_extension_for_class(x509.ExtendedKeyUsage).value)


def _dias(certificado: x509.Certificate) -> int:
    return round((certificado.not_valid_after_utc - datetime.now(UTC)) / timedelta(days=1))


def test_spec0016_e4_arbol_usos_y_vigencias(tmp_path: Path) -> None:
    assert emitir(tmp_path, ["broker", "10.0.0.7"]) == ["ca", "broker", "app"]
    ca = _cert(tmp_path / "ca" / "ca.pem")
    restriccion = ca.extensions.get_extension_for_class(x509.BasicConstraints)
    assert restriccion.critical and restriccion.value.ca and restriccion.value.path_length == 0
    clave = ca.public_key()
    assert isinstance(clave, ec.EllipticCurvePublicKey) and clave.curve.name == "secp256r1"
    assert _dias(ca) == 5 * 365
    assert _usos(tmp_path / "broker" / "cert.pem") == [ExtendedKeyUsageOID.SERVER_AUTH]
    assert _usos(tmp_path / "app" / "cert.pem") == [ExtendedKeyUsageOID.CLIENT_AUTH]
    for parte in ("broker", "app"):
        certificado = _cert(tmp_path / parte / "cert.pem")
        certificado.verify_directly_issued_by(ca)
        assert _dias(certificado) == 90
        assert (tmp_path / parte / "ca.pem").read_bytes() == (
            tmp_path / "ca" / "ca.pem"
        ).read_bytes()
    nombres = (
        _cert(tmp_path / "broker" / "cert.pem")
        .extensions.get_extension_for_class(x509.SubjectAlternativeName)
        .value
    )
    assert nombres.get_values_for_type(x509.DNSName) == ["broker"]
    assert [str(ip) for ip in nombres.get_values_for_type(x509.IPAddress)] == ["10.0.0.7"]


def test_spec0016_e3_la_clave_de_la_ca_solo_esta_en_ca(tmp_path: Path) -> None:
    emitir(tmp_path, ["broker"])
    clave_ca = (tmp_path / "ca" / "ca.key").read_bytes()
    for parte in ("broker", "app"):
        assert sorted(a.name for a in (tmp_path / parte).iterdir()) == [
            "ca.pem",
            "cert.pem",
            "clave.pem",
        ]
        assert all(a.read_bytes() != clave_ca for a in (tmp_path / parte).iterdir())


@pytest.mark.skipif(not POSIX, reason="permisos POSIX")
def test_spec0016_e4_las_claves_nacen_0600(tmp_path: Path) -> None:
    anterior = os.umask(0)
    try:
        emitir(tmp_path, ["broker"])
    finally:
        os.umask(anterior)
    for clave in ("ca/ca.key", "broker/clave.pem", "app/clave.pem"):
        assert stat.S_IMODE((tmp_path / clave).stat().st_mode) == 0o600
    assert stat.S_IMODE((tmp_path / "ca").stat().st_mode) == 0o700


def test_spec0016_p08_renovar_reutiliza_la_ca_y_el_archivo(tmp_path: Path) -> None:
    emitir(tmp_path, ["broker"])
    ca = (tmp_path / "ca" / "ca.pem").read_bytes()
    cert = tmp_path / "broker" / "cert.pem"
    antes, inodo = cert.read_bytes(), cert.stat().st_ino
    if POSIX:
        cert.chmod(0o644)
    assert emitir(tmp_path, ["broker"], dias=30) == ["broker", "app"]
    assert (tmp_path / "ca" / "ca.pem").read_bytes() == ca
    # El mismo archivo (lo que ve un montaje suelto), con contenido nuevo y sus permisos.
    assert cert.stat().st_ino == inodo and cert.read_bytes() != antes
    if POSIX:
        assert stat.S_IMODE(cert.stat().st_mode) == 0o644
    assert _dias(_cert(cert)) == 30


@pytest.mark.parametrize(
    ("solo", "cambia", "queda"), [("servidor", "broker", "app"), ("cliente", "app", "broker")]
)
def test_spec0016_p08_solo_uno(tmp_path: Path, solo: str, cambia: str, queda: str) -> None:
    emitir(tmp_path, ["broker"])
    antes = {p: (tmp_path / p / "cert.pem").read_bytes() for p in ("broker", "app")}
    nombres = ["broker"] if solo == "servidor" else []
    assert emitir(tmp_path, nombres, solo=solo) == [cambia]  # type: ignore[arg-type]
    assert (tmp_path / cambia / "cert.pem").read_bytes() != antes[cambia]
    assert (tmp_path / queda / "cert.pem").read_bytes() == antes[queda]


@pytest.mark.parametrize(
    "nombre",
    ["con espacio", "*.interno", "999.999.999.999", "-guion", "a_b", "x" * 254, "", "a..b"],
)
def test_spec0016_rf05_nombre_invalido_sin_reflejarlo(tmp_path: Path, nombre: str) -> None:
    with pytest.raises(ErrorEmision) as error:
        emitir(tmp_path, ["broker", nombre])
    assert "número 2" in str(error.value)
    assert not nombre or nombre not in str(error.value)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("dias", [0, -1, 398])
def test_spec0016_rf05_vigencia_acotada(tmp_path: Path, dias: int) -> None:
    with pytest.raises(ErrorEmision, match="--dias"):
        emitir(tmp_path, ["broker"], dias)


def test_spec0016_rf05_sin_nombre(tmp_path: Path) -> None:
    with pytest.raises(ErrorEmision, match="--nombre"):
        emitir(tmp_path, [])


def test_spec0016_p08_una_ca_a_medias_no_se_reemplaza(tmp_path: Path) -> None:
    emitir(tmp_path, ["broker"])
    (tmp_path / "ca" / "ca.key").unlink()
    ca = (tmp_path / "ca" / "ca.pem").read_bytes()
    with pytest.raises(ErrorEmision, match="CA"):
        emitir(tmp_path, ["broker"])
    assert (tmp_path / "ca" / "ca.pem").read_bytes() == ca


def test_spec0016_p08_la_hoja_no_vive_mas_que_la_ca(tmp_path: Path) -> None:
    emitir(tmp_path, ["broker"], ahora=datetime.now(UTC) - timedelta(days=5 * 365 - 10))
    emitir(tmp_path, ["broker"])
    ca = _cert(tmp_path / "ca" / "ca.pem")
    assert _cert(tmp_path / "broker" / "cert.pem").not_valid_after_utc == ca.not_valid_after_utc


def test_spec0016_e4_el_comando_no_imprime_claves_ni_rutas(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["emitir", "--salida", str(tmp_path), "--nombre", "broker"]) == 0
    assert main(["emitir", "--salida", str(tmp_path), "--nombre", "mal nombre"]) == 2
    salida = capsys.readouterr()
    for texto in (salida.out, salida.err):
        assert "BEGIN" not in texto and str(tmp_path) not in texto and "mal nombre" not in texto
    assert "ca.key" in salida.out


@pytest.mark.skipif(not POSIX, reason="Permisos de POSIX")
def test_spec0016_legible_abre_las_hojas_y_nunca_la_clave_de_la_ca(tmp_path: Path) -> None:
    assert main(["emitir", "--salida", str(tmp_path), "--nombre", "broker", "--legible"]) == 0
    modo = {
        str(ruta.relative_to(tmp_path)): stat.S_IMODE(ruta.stat().st_mode)
        for ruta in tmp_path.rglob("*")
    }
    for carpeta in ("broker", "app"):
        assert modo[carpeta] == 0o755
        assert {modo[f"{carpeta}/{n}"] for n in ("ca.pem", "cert.pem", "clave.pem")} == {0o644}
    assert modo["ca/ca.key"] == 0o600 and modo["ca"] & 0o077 == 0
