"""SPEC-0016 E9, RF-08 y P-07: hacia dónde se acepta un canal con el broker en claro."""

import pytest

from app.egresos import UrlInvalida, validar_url_broker


@pytest.mark.parametrize(
    "url",
    [
        "http://broker:8001",
        "http://broker_2:8001",
        "http://localhost:8001",
        "http://127.0.0.1:8001",
        "http://127.9.9.9:8001",
        "http://[::1]:8001",
        "https://broker:8001",
        "https://broker.ejemplo.cl:8001",
        "https://10.0.0.7:8001",
        "https://[fd00::1]:8001",
    ],
)
def test_spec0016_e9_urls_aceptadas(url: str) -> None:
    assert validar_url_broker(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "http://broker.ejemplo.cl:8001",
        "http://broker.interno:8001",
        "http://localhost.:8001",
        "http://10.0.0.7:8001",
        "http://192.168.1.5:8001",
        "http://0.0.0.0:8001",
        "http://[fd00::1]:8001",
        "http://2130706433:8001",
        "http://0x7f000001:8001",
        "http://3232235777:8001",
    ],
)
def test_spec0016_e9_en_claro_no_sale_de_la_maquina(url: str) -> None:
    with pytest.raises(UrlInvalida) as error:
        validar_url_broker(url)
    assert "SECRETOS_BROKER_URL" in str(error.value) and url not in str(error.value)


@pytest.mark.parametrize("url", ["ftp://broker", "http://u:p@broker:8001", "broker:8001"])
def test_spec0016_lo_de_siempre_sigue_invalido(url: str) -> None:
    with pytest.raises(UrlInvalida):
        validar_url_broker(url)
