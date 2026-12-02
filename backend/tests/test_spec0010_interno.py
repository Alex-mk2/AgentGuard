"""SPEC-0010 P-05: el canal interno hacia el broker. Destino fijo, sin redirecciones ni proxies, con
tope de tamaño y errores sin la URL."""

import asyncio

import httpx
import pytest

from app.egresos import CanalCaido, ClienteInterno, UrlInvalida
from app.egresos.interno import MAX_BYTES, validar_url

TOKEN = "t" * 40


def cliente(manejador: object) -> ClienteInterno:
    return ClienteInterno("http://broker:8001/", TOKEN, httpx.MockTransport(manejador))  # type: ignore[arg-type]


def pedir(canal: ClienteInterno) -> object:
    return asyncio.run(canal.pedir("GET", "/interno/v1/estado"))


@pytest.mark.parametrize(
    "url",
    [
        "ftp://broker",
        "http://",
        "http://usuario:clave@broker",
        "http://broker?x=1",
        "http://broker#a",
        "http://broker:puerto",
        "broker:8001",
    ],
)
def test_spec0010_url_invalida_sin_reflejarla(url: str) -> None:
    with pytest.raises(UrlInvalida) as error:
        validar_url(url)
    assert url not in str(error.value)


@pytest.mark.parametrize("url", ["http://broker:8001", "https://broker.interno/base/"])
def test_spec0010_d03_acepta_http_y_https(url: str) -> None:
    assert validar_url(url) == url.rstrip("/")


def test_spec0010_lleva_el_token_y_no_sigue_redirecciones() -> None:
    vistas: list[httpx.Request] = []

    def manejador(peticion: httpx.Request) -> httpx.Response:
        vistas.append(peticion)
        return httpx.Response(302, headers={"location": "http://otro/"}, json={})

    respuesta = pedir(cliente(manejador))
    assert respuesta.estado == 302  # type: ignore[attr-defined]
    assert len(vistas) == 1
    assert vistas[0].headers["authorization"] == f"Bearer {TOKEN}"
    assert str(vistas[0].url) == "http://broker:8001/interno/v1/estado"


@pytest.mark.parametrize(
    "respuesta",
    [
        httpx.Response(200, content=b"no es json"),
        httpx.Response(200, content=b"x" * (MAX_BYTES + 1)),
    ],
)
def test_spec0010_respuesta_rara_es_canal_caido(respuesta: httpx.Response) -> None:
    with pytest.raises(CanalCaido) as error:
        pedir(cliente(lambda _: respuesta))
    assert "broker" not in str(error.value)


def test_spec0010_conexion_rechazada_es_canal_caido() -> None:
    def manejador(peticion: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("rechazada http://broker:8001", request=peticion)

    with pytest.raises(CanalCaido) as error:
        pedir(cliente(manejador))
    assert str(error.value) == ""


def test_spec0010_repr_sin_token() -> None:
    assert TOKEN not in repr(cliente(lambda _: httpx.Response(200)))
