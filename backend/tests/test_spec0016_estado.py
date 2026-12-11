"""SPEC-0016 E7, E8, E10 y RF-07: qué dicen del canal el broker y `app`, y los avisos. Nunca rutas,
claves ni números de serie."""

import ssl
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography import x509
from fastapi.testclient import TestClient

import app.pki.contexto
from app.broker import ConfigBroker, Despacho, crear_app_broker
from app.core.config import Settings
from app.secretos.broker import AVISO_CANAL_EN_CLARO, AVISO_ORIGEN_PAGINA
from app.secretos.remoto import ERROR_CERTIFICADO
from tests.broker_util import TOKEN_SERVICIO, URL_BROKER, URL_CANAL
from tests.dobles.dependencias import DobleDependencia
from tests.identidad_util import APROBADOR
from tests.secretos_util import ApiFalsa
from tests.test_spec0010_principal import ESTADO, armar
from tests.tls_util import arbol

HTTPS = "https://broker:8001"
CON_TOKEN = {"Authorization": f"Bearer {TOKEN_SERVICIO}"}


@pytest.fixture
def certs(tmp_path: Path) -> Path:
    return arbol(tmp_path / "certs")


def _fecha(dias: float) -> str:
    return (datetime.now(UTC) + timedelta(days=dias)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _informe(**canal: Any) -> dict[str, Any]:
    base = {"modo": "tls_mutuo", "broker_vence": _fecha(80), "ca_vence": _fecha(1000)}
    return {"secretos": [], "acciones": [], "max_por_minuto": 60, "canal": base | canal}


def _aprobacion(pagina: str) -> dict[str, Any]:
    return {
        "verificada": True,
        "error": None,
        "rp_id": "localhost",
        "pagina": pagina,
        "usuarios": [],
        "aprobadores": 0,
        "credenciales": [],
        "acciones_siempre": [],
        "anuncios": 0,
        "firmas": 0,
    }


def _estado(
    settings: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    certs: Path,
    broker: Callable[[httpx.Request], httpx.Response] | None,
    https: bool = True,
) -> dict[str, Any]:
    """`GET /secretos/estado` de `app`. `broker`: lo que responde el broker; sin él, el de verdad
    en la misma prueba (en claro)."""
    if https:
        settings = settings.model_copy(
            update={
                "secretos_broker_ca": str(certs / "app" / "ca.pem"),
                "secretos_broker_cert": str(certs / "app" / "cert.pem"),
                "secretos_broker_clave": str(certs / "app" / "clave.pem"),
            }
        )
    app_ = armar(
        settings,
        postgres,
        tmp_path,
        ApiFalsa(),
        broker=broker,
        url=HTTPS if https else URL_BROKER,
    )
    with TestClient(app_) as cliente:
        respuesta = cliente.get(ESTADO, headers=APROBADOR)
    assert respuesta.status_code == 200
    _sin_nada_privado(respuesta.text, certs)
    datos: dict[str, Any] = respuesta.json()
    return datos


def _sin_nada_privado(texto: str, certs: Path) -> None:
    assert str(certs) not in texto and "PRIVATE KEY" not in texto and "BEGIN CERT" not in texto
    for nombre in ("app", "broker"):
        pem = (certs / nombre / "cert.pem").read_bytes()
        try:
            serie = x509.load_pem_x509_certificate(pem).serial_number
        except ValueError:
            continue  # la prueba lo reemplazó por basura
        assert str(serie) not in texto and f"{serie:x}" not in texto.lower()


def _responde(informe: dict[str, Any]) -> Callable[[httpx.Request], httpx.Response]:
    return lambda _: httpx.Response(200, json=informe)


def _avisos_de_vencimiento(estado: dict[str, Any]) -> list[str]:
    return [a for a in estado["avisos"] if "venc" in a]


def test_spec0016_e8_tls_mutuo_con_fechas_y_sin_avisos(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path, certs: Path
) -> None:
    informe = _informe(ca_vence=_fecha(500))
    estado = _estado(settings_prueba, postgres, tmp_path, certs, _responde(informe))
    canal = estado["canal"]
    assert canal["modo"] == "tls_mutuo" and canal["error"] is None
    assert (
        canal["app_vence"].endswith("Z")
        and canal["broker_vence"] == informe["canal"]["broker_vence"]
    )
    assert canal["ca_vence"] == informe["canal"]["ca_vence"]  # la CA que vence antes
    assert AVISO_CANAL_EN_CLARO not in estado["avisos"]
    assert _avisos_de_vencimiento(estado) == []


def test_spec0016_e8_avisa_desde_14_dias_antes_y_si_ya_vencio(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path
) -> None:
    certs = arbol(tmp_path / "certs", dias=10)
    informe = _informe(broker_vence=_fecha(-1), ca_vence=_fecha(13.5))
    estado = _estado(settings_prueba, postgres, tmp_path, certs, _responde(informe))
    avisos = " | ".join(_avisos_de_vencimiento(estado))
    assert "El certificado de AgentGuard para el canal vence en 9 días" in avisos
    assert "El certificado del broker venció" in avisos
    assert "La CA del canal vence en 13 días" in avisos


def test_spec0016_e10_en_claro_avisa_siempre(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path, certs: Path
) -> None:
    estado = _estado(settings_prueba, postgres, tmp_path, certs, None, https=False)
    assert estado["canal"] == {
        "modo": "en_claro",
        "app_vence": None,
        "broker_vence": None,
        "ca_vence": None,
        "pagina_https": False,
        "error": None,
    }
    assert AVISO_CANAL_EN_CLARO in estado["avisos"]


def test_spec0016_e10_si_el_broker_dice_en_claro_no_es_tls_mutuo(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path, certs: Path
) -> None:
    informe = _informe(modo="en_claro", broker_vence=None, ca_vence=None)
    estado = _estado(settings_prueba, postgres, tmp_path, certs, _responde(informe))
    assert estado["canal"]["modo"] == "en_claro" and AVISO_CANAL_EN_CLARO in estado["avisos"]


def test_spec0016_e8_si_el_certificado_no_se_verifica_app_informa_lo_suyo(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path, certs: Path
) -> None:
    def rechaza(peticion: httpx.Request) -> httpx.Response:
        detalle = ssl.SSLCertVerificationError("el certificado de /ruta/secreta no sirve")
        raise httpx.ConnectError("TLS", request=peticion) from detalle

    estado = _estado(settings_prueba, postgres, tmp_path, certs, rechaza)
    canal = estado["canal"]
    assert canal["modo"] == "tls_mutuo" and canal["error"] == ERROR_CERTIFICADO
    assert canal["app_vence"] and canal["ca_vence"] and canal["broker_vence"] is None
    assert estado["broker"]["alcanzable"] is False and "secreta" not in str(estado)


@pytest.mark.parametrize(
    ("pagina_https", "origen", "avisa"),
    [
        (True, "http://localhost:8002", True),
        (True, "https://firma.ejemplo.cl", False),
        (False, "http://localhost:8002", False),
    ],
)
def test_spec0016_d03_pagina_https_con_origen_http(
    settings_prueba: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    certs: Path,
    pagina_https: bool,
    origen: str,
    avisa: bool,
) -> None:
    informe = _informe(pagina_https=pagina_https) | {"aprobacion": _aprobacion(origen)}
    estado = _estado(settings_prueba, postgres, tmp_path, certs, _responde(informe))
    assert (AVISO_ORIGEN_PAGINA in estado["avisos"]) is avisa


def test_spec0016_un_broker_anterior_no_informa_el_canal(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path, certs: Path
) -> None:
    informe = _informe()
    del informe["canal"]
    estado = _estado(settings_prueba, postgres, tmp_path, certs, _responde(informe))
    assert estado["canal"]["modo"] == "tls_mutuo" and estado["canal"]["broker_vence"] is None


def _broker(certs: Path | None) -> Despacho:
    ajustes = (
        {}
        if certs is None
        else {
            "broker_tls_cert": str(certs / "broker" / "cert.pem"),
            "broker_tls_clave": str(certs / "broker" / "clave.pem"),
            "broker_tls_ca_clientes": str(certs / "broker" / "ca.pem"),
        }
    )
    config = ConfigBroker(**ajustes)  # type: ignore[arg-type]
    return crear_app_broker(config, {"AGENTGUARD_BROKER_TOKEN": TOKEN_SERVICIO})


def _canal_del_broker(cliente: TestClient) -> dict[str, Any]:
    respuesta = cliente.get("/interno/v1/estado", headers=CON_TOKEN)
    assert respuesta.status_code == 200
    canal: dict[str, Any] = respuesta.json()["canal"]
    return canal


def test_spec0016_rf07_el_broker_informa_su_canal(certs: Path) -> None:
    with TestClient(_broker(certs), base_url=URL_CANAL) as cliente:
        canal = _canal_del_broker(cliente)
        _sin_nada_privado(str(canal), certs)
    assert canal["modo"] == "tls_mutuo" and canal["error"] is None
    assert canal["broker_vence"] < canal["ca_vence"] and canal["app_vence"] is None


def test_spec0016_rf07_el_broker_en_claro(certs: Path) -> None:
    with TestClient(_broker(None), base_url=URL_CANAL) as cliente:
        canal = _canal_del_broker(cliente)
    assert canal["modo"] == "en_claro" and canal["broker_vence"] is None


def test_spec0016_e7_un_archivo_nuevo_que_no_sirve_se_informa(
    certs: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app.pki.contexto, "CADA_S", 0.0)
    with TestClient(_broker(certs), base_url=URL_CANAL) as cliente:
        antes = _canal_del_broker(cliente)
        (certs / "broker" / "cert.pem").write_text("basura")
        despues = _canal_del_broker(cliente)
        _sin_nada_privado(str(despues), certs)
    assert despues["error"] == "BROKER_TLS_CERT: no es un certificado PEM"
    assert despues["broker_vence"] == antes["broker_vence"]  # queda el anterior
