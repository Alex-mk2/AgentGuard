"""SPEC-0009 por HTTP: ingreso, cookie, CSRF, roles y las rutas administrativas de los módulos."""

import logging
from collections.abc import Iterator
from dataclasses import replace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import crear_app
from tests.dobles.dependencias import DobleDependencia
from tests.dobles.personas import AlmacenPersonasMemoria
from tests.identidad_util import (
    APROBADOR,
    CLAVE,
    COOKIE_APROBADOR,
    LECTOR,
    identidad_de_prueba,
)
from tests.secretos_util import TOKEN_ADMIN, TOKEN_SOPORTE, entorno

SESION = "/api/v1/identidad/sesion"
YO = "/api/v1/identidad/yo"
CSRF = {"X-AgentGuard-CSRF": "1"}


@pytest.fixture
def almacen() -> AlmacenPersonasMemoria:
    return AlmacenPersonasMemoria()


@pytest.fixture
def app(
    settings_prueba: Settings, postgres: DobleDependencia, almacen: AlmacenPersonasMemoria
) -> FastAPI:
    return crear_app(
        settings_prueba,
        [postgres],
        entorno=entorno(),
        identidad=identidad_de_prueba(almacen),
    )


@pytest.fixture
def cliente(app: FastAPI, caplog: pytest.LogCaptureFixture) -> Iterator[TestClient]:
    """Por https: el cliente guarda y manda la cookie `Secure` como un navegador."""
    caplog.set_level(logging.DEBUG)
    with TestClient(app, base_url="https://testserver", raise_server_exceptions=False) as c:
        yield c
    assert CLAVE not in caplog.text  # RF-03


def ingresar(cliente: TestClient, usuario: str = "ana", clave: str = CLAVE) -> int:
    codigo: int = cliente.post(SESION, json={"usuario": usuario, "clave": clave}).status_code
    return codigo


# --- H1: ingreso y sesión


def test_spec0009_e1_ingreso_fija_la_cookie(cliente: TestClient) -> None:
    respuesta = cliente.post(SESION, json={"usuario": "ana", "clave": CLAVE})
    assert respuesta.status_code == 204
    cookie = respuesta.headers["set-cookie"]
    assert cookie.startswith("__Host-agentguard=")
    partes = {p.strip().lower() for p in cookie.split(";")}
    assert {"httponly", "secure", "path=/", "samesite=strict"} <= partes
    assert "max-age=43200" in partes
    assert not any(p.startswith("domain") for p in partes)
    yo = cliente.get(YO)
    assert yo.status_code == 200
    assert yo.json() == {"usuario": "ana", "nombre": "Ana", "rol": "aprobador"}


@pytest.mark.parametrize(
    ("usuario", "clave"),
    [("ana", "otra-clave-cualquiera"), ("nadie", CLAVE)],
    ids=["clave-erronea", "usuario-inexistente"],
)
def test_spec0009_e1_mismo_401_exista_o_no(cliente: TestClient, usuario: str, clave: str) -> None:
    respuesta = cliente.post(SESION, json={"usuario": usuario, "clave": clave})
    assert respuesta.status_code == 401
    assert respuesta.json() == {"detail": "Usuario o clave incorrectos"}
    assert "set-cookie" not in respuesta.headers


@pytest.mark.parametrize(
    "cuerpo",
    [
        None,
        [],
        {"usuario": "ana"},
        {"usuario": "ana", "clave": CLAVE, "extra": 1},
        {"usuario": 1, "clave": CLAVE},
        {"usuario": "ana", "clave": ""},
        {"usuario": "x" * 65, "clave": CLAVE},
        {"usuario": "ana", "clave": "y" * 1025},
    ],
)
def test_spec0009_rf03_422_sin_reflejar(cliente: TestClient, cuerpo: object) -> None:
    respuesta = cliente.post(SESION, json=cuerpo)
    assert respuesta.status_code == 422
    assert CLAVE not in respuesta.text and "xxxxx" not in respuesta.text
    assert "yyyyy" not in respuesta.text


def test_spec0009_e4_salir(cliente: TestClient) -> None:
    assert ingresar(cliente) == 204
    assert cliente.delete(SESION).status_code == 403  # sin la cabecera CSRF
    assert cliente.get(YO).status_code == 200
    salida = cliente.delete(SESION, headers=CSRF)
    assert salida.status_code == 204
    assert "__Host-agentguard=" in salida.headers["set-cookie"]
    assert cliente.get(YO).status_code == 401
    assert cliente.delete(SESION, headers=CSRF).status_code == 204  # ya sin sesión


def test_spec0009_e4_yo_sin_sesion(cliente: TestClient) -> None:
    respuesta = cliente.get(YO)
    assert respuesta.status_code == 401
    assert respuesta.json() == {"detail": "Inicia sesión en el dashboard"}


def test_spec0009_e10_token_de_agente_no_es_persona(cliente: TestClient) -> None:
    assert cliente.get(YO, headers={"Authorization": f"Bearer {TOKEN_SOPORTE}"}).status_code == 401


# --- H5: ataques al ingreso


def test_spec0009_e17_el_sexto_intento_da_429(cliente: TestClient) -> None:
    for _ in range(5):
        assert ingresar(cliente, clave="otra-clave-cualquiera") == 401
    respuesta = cliente.post(SESION, json={"usuario": "ana", "clave": CLAVE})
    assert respuesta.status_code == 429
    assert int(respuesta.headers["retry-after"]) > 0
    assert "set-cookie" not in respuesta.headers


@pytest.mark.parametrize("origen", ["https://malo.ejemplo", "null", "https://testserver.malo"])
def test_spec0009_e18_otro_origen_no_inicia_sesion(cliente: TestClient, origen: str) -> None:
    respuesta = cliente.post(
        SESION, json={"usuario": "ana", "clave": CLAVE}, headers={"Origin": origen}
    )
    assert respuesta.status_code == 403
    assert "set-cookie" not in respuesta.headers


def test_spec0009_e18_el_origen_propio_si(cliente: TestClient) -> None:
    respuesta = cliente.post(
        SESION, json={"usuario": "ana", "clave": CLAVE}, headers={"Origin": "https://testserver"}
    )
    assert respuesta.status_code == 204


def test_spec0009_e19_sin_cache(cliente: TestClient) -> None:
    assert (
        cliente.post(SESION, json={"usuario": "ana", "clave": "x"}).headers["cache-control"]
        == "no-store"
    )
    assert ingresar(cliente) == 204
    assert cliente.get(YO).headers["cache-control"] == "no-store"
    assert cliente.get("/api/v1/secretos/estado").headers["cache-control"] == "no-store"


def test_spec0009_rf02_base_caida_503(cliente: TestClient, almacen: AlmacenPersonasMemoria) -> None:
    almacen.caida = True
    assert ingresar(cliente) == 503
    assert cliente.get("/api/v1/secretos/estado", headers=APROBADOR).status_code == 503


# --- H3: las rutas administrativas de los módulos (E9 a E11)

LECTURAS = [
    "/api/v1/secretos/estado",
    "/api/v1/egresos/estado",
    "/api/v1/inyeccion/estado",
    "/api/v1/aprobacion/solicitudes",
    "/api/v1/aprobacion/estado",
    "/api/v1/mcp/estado",
]
ESCRITURAS = [
    ("POST", "/api/v1/aprobacion/solicitudes/no-existe/decision", {"decision": "aprobar"}),
    ("DELETE", "/api/v1/inyeccion/sesiones/no-existe", None),
]


def pedir(
    cliente: TestClient, metodo: str, ruta: str, cuerpo: object, cabeceras: dict[str, str]
) -> int:
    codigo: int = cliente.request(metodo, ruta, json=cuerpo, headers=cabeceras).status_code
    return codigo


@pytest.mark.parametrize("ruta", LECTURAS)
def test_spec0009_e11_lecturas(cliente: TestClient, ruta: str) -> None:
    assert cliente.get(ruta).status_code == 401
    # D-02: el token de administración ya no abre nada.
    assert cliente.get(ruta, headers={"Authorization": f"Bearer {TOKEN_ADMIN}"}).status_code == 401
    assert (
        cliente.get(ruta, headers={"Authorization": f"Bearer {TOKEN_SOPORTE}"}).status_code == 401
    )
    assert cliente.get(ruta, headers=LECTOR).status_code not in (401, 403)
    assert cliente.get(ruta, headers=APROBADOR).status_code not in (401, 403)


@pytest.mark.parametrize(("metodo", "ruta", "cuerpo"), ESCRITURAS)
def test_spec0009_e10_escrituras(
    cliente: TestClient, metodo: str, ruta: str, cuerpo: object
) -> None:
    admin = {"Authorization": f"Bearer {TOKEN_ADMIN}"}
    assert pedir(cliente, metodo, ruta, cuerpo, admin) == 401
    assert pedir(cliente, metodo, ruta, cuerpo, LECTOR) == 403
    assert pedir(cliente, metodo, ruta, cuerpo, APROBADOR) not in (401, 403)


@pytest.mark.parametrize(("metodo", "ruta", "cuerpo"), ESCRITURAS)
@pytest.mark.parametrize(
    "cabeceras",
    [
        {"Cookie": f"__Host-agentguard={COOKIE_APROBADOR}"},
        {**APROBADOR, "Origin": "https://malo.ejemplo"},
        {"Cookie": f"__Host-agentguard={COOKIE_APROBADOR}", "X-AgentGuard-CSRF": "0"},
    ],
    ids=["sin-cabecera", "otro-origen", "cabecera-distinta"],
)
def test_spec0009_e18_escritura_sin_csrf_403(
    cliente: TestClient, metodo: str, ruta: str, cuerpo: object, cabeceras: dict[str, str]
) -> None:
    assert pedir(cliente, metodo, ruta, cuerpo, cabeceras) == 403


def test_spec0009_e10_lector_con_token_de_agente_no_mezcla(cliente: TestClient) -> None:
    """Con la cookie manda la persona: un `lector` no cierra sesiones aunque mande un token."""
    cabeceras = {**LECTOR, "Authorization": f"Bearer {TOKEN_SOPORTE}"}
    assert (
        cliente.delete("/api/v1/inyeccion/sesiones/no-existe", headers=cabeceras).status_code == 403
    )


def test_spec0009_rol_bajado_rige_en_el_pedido_siguiente(
    cliente: TestClient, almacen: AlmacenPersonasMemoria
) -> None:
    ruta = "/api/v1/inyeccion/sesiones/no-existe"
    assert cliente.delete(ruta, headers=APROBADOR).status_code == 404
    almacen.cuentas["ana"] = replace(almacen.cuentas["ana"], rol="lector")
    assert cliente.delete(ruta, headers=APROBADOR).status_code == 403


def test_spec0009_e11b_aviso_de_la_variable_obsoleta(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: object
) -> None:
    from tests.secretos_util import CONFIG, escribir

    settings = settings_prueba.model_copy(
        update={"secretos_config": escribir(tmp_path, CONFIG)}  # type: ignore[arg-type]
    )
    variables = entorno(AGENTGUARD_ADMIN_TOKEN=TOKEN_ADMIN)
    app = crear_app(settings, [postgres], entorno=variables, identidad=identidad_de_prueba())
    with TestClient(app) as cliente:
        estado = cliente.get("/api/v1/secretos/estado", headers=APROBADOR).json()
    assert any("AGENTGUARD_ADMIN_TOKEN ya no se usa" in aviso for aviso in estado["avisos"])
    assert TOKEN_ADMIN not in str(estado)
