"""SPEC-0014 E5, P-06: el aprobador registra su passkey desde el dashboard y copia el bloque para el
broker. Sin navegador: `tests/firma_util.Autenticador` arma el `clientDataJSON` del registro."""

import asyncio
import base64
import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.firma import ConfiguracionAprobadores, de_b64url, desde_config
from app.identidad import Passkey, Passkeys
from tests.broker_util import crear_app
from tests.dobles.aprobaciones import AlmacenMemoria
from tests.dobles.dependencias import DobleDependencia
from tests.dobles.passkeys import AlmacenPasskeysMemoria
from tests.egresos_util import ResolutorFalso, escribir_egresos
from tests.firma_util import Autenticador
from tests.identidad_util import APROBADOR, identidad_de_prueba
from tests.identidad_util import LECTOR as PERSONA_LECTORA
from tests.secretos_util import TOKEN_SOPORTE, ApiFalsa, entorno, escribir
from tests.test_spec0006_api import configuracion

ORIGEN = "http://testserver"
PASSKEYS = "/api/v1/identidad/passkeys"
CON_ORIGEN = {**APROBADOR, "Origin": ORIGEN}


@pytest.fixture
def almacen() -> AlmacenPasskeysMemoria:
    return AlmacenPasskeysMemoria()


def armar(
    settings: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    almacen: AlmacenPasskeysMemoria,
    aprobaciones: AlmacenMemoria | None = None,
    api: ApiFalsa | None = None,
    aprobadores: Path | None = None,
) -> TestClient:
    cambios: dict[str, Any] = {
        "secretos_config": escribir(tmp_path, configuracion()),
        "egresos_config": escribir_egresos(tmp_path),
    }
    app = crear_app(
        settings.model_copy(update=cambios),
        [postgres],
        entorno=entorno(),
        transporte_saliente=(api or ApiFalsa()).transporte,
        resolutor=ResolutorFalso(),
        aprobaciones=aprobaciones or AlmacenMemoria(),
        identidad=identidad_de_prueba(),
        passkeys=Passkeys(almacen),
        aprobadores=aprobadores,
    )
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def cliente(
    settings_prueba: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    almacen: AlmacenPasskeysMemoria,
    caplog: pytest.LogCaptureFixture,
) -> Iterator[TestClient]:
    caplog.set_level(logging.DEBUG)
    with armar(settings_prueba, postgres, tmp_path, almacen) as cliente:
        yield cliente


def registrar(
    cliente: TestClient,
    autenticador: Autenticador,
    nombre: str = "Windows Hello",
    origen: str = ORIGEN,
    **alterar: Any,
) -> Any:
    desafio = cliente.post(f"{PASSKEYS}/desafio", headers=APROBADOR)
    assert desafio.status_code == 200, desafio.text
    reto = de_b64url(desafio.json()["desafio"], 64)
    datos = {**autenticador.registro(reto, origen=origen), "nombre": nombre, **alterar}
    return cliente.post(PASSKEYS, json=datos, headers=CON_ORIGEN)


# --- E5: alta, lista y bloque


@pytest.mark.parametrize("algoritmo", [-7, -8, -257])
def test_spec0014_e5_alta_por_algoritmo(cliente: TestClient, algoritmo: int) -> None:
    autenticador = Autenticador(algoritmo, usuario="ana")
    respuesta = registrar(cliente, autenticador)
    assert respuesta.status_code == 201, respuesta.text
    creada = respuesta.json()
    assert creada["id"] == autenticador.id and creada["algoritmo"] == algoritmo
    lista = cliente.get(PASSKEYS, headers=APROBADOR).json()["passkeys"]
    assert [p["id"] for p in lista] == [autenticador.id]


def test_spec0014_e5_el_bloque_pega_en_aprobadores(cliente: TestClient) -> None:
    """El bloque se pega tal cual en `aprobadores` y el broker lo carga."""
    autenticador = Autenticador(-257, usuario="ana")
    bloque = registrar(cliente, autenticador).json()["bloque"]
    config = ConfiguracionAprobadores.model_validate(
        {
            "rp_id": "localhost",
            "origenes_pagina": ["http://localhost:8000"],
            "aprobadores": [bloque],
        }
    )
    cargada = desde_config(config)
    assert cargada.credenciales[autenticador.id].usuario == "ana"


def test_spec0014_e5_desafio_trae_lo_necesario(cliente: TestClient) -> None:
    registrar(cliente, Autenticador(-7, usuario="ana"))
    datos = cliente.post(f"{PASSKEYS}/desafio", headers=APROBADOR).json()
    assert datos["rp_id"] == "testserver" and datos["usuario"] == "ana"
    assert datos["algoritmos"] == [-257, -8, -7] and len(datos["excluir"]) == 1
    assert "ana" not in datos["usuario_id"]  # el id de WebAuthn no revela al usuario


def test_spec0014_e5_baja(cliente: TestClient) -> None:
    autenticador = Autenticador(-7, usuario="ana")
    registrar(cliente, autenticador)
    assert cliente.delete(f"{PASSKEYS}/{autenticador.id}", headers=APROBADOR).status_code == 204
    assert cliente.delete(f"{PASSKEYS}/{autenticador.id}", headers=APROBADOR).status_code == 404
    assert cliente.get(PASSKEYS, headers=APROBADOR).json()["passkeys"] == []


def test_spec0014_e5_tope_por_persona(cliente: TestClient) -> None:
    for _ in range(5):
        assert registrar(cliente, Autenticador(-8, usuario="ana")).status_code == 201
    assert registrar(cliente, Autenticador(-8, usuario="ana")).status_code == 409


def test_spec0014_e5_la_misma_passkey_dos_veces(cliente: TestClient) -> None:
    autenticador = Autenticador(-7, usuario="ana")
    assert registrar(cliente, autenticador).status_code == 201
    assert registrar(cliente, autenticador).status_code == 409


# --- P-06: registros que no valen


def _tipo(respuesta: Any) -> str:
    assert respuesta.status_code == 422, respuesta.text
    tipo: str = respuesta.json()["detail"][0]["type"]
    return tipo


def test_spec0014_p06_origen_distinto(cliente: TestClient) -> None:
    respuesta = registrar(cliente, Autenticador(-7), origen="https://atacante.example")
    assert _tipo(respuesta) == "registro_origen"  # SPEC-0015 P-04: motivo propio


def test_spec0014_p06_sin_cabecera_origin(cliente: TestClient) -> None:
    desafio = cliente.post(f"{PASSKEYS}/desafio", headers=APROBADOR).json()
    datos = Autenticador(-7).registro(de_b64url(desafio["desafio"], 64))
    respuesta = cliente.post(PASSKEYS, json={**datos, "nombre": "x"}, headers=APROBADOR)
    assert respuesta.json()["detail"][0]["loc"] == ["body", "origen"]


def test_spec0014_p06_desafio_ajeno_o_sin_pedir(cliente: TestClient) -> None:
    autenticador = Autenticador(-7)
    datos = autenticador.registro(b"r" * 32, origen=ORIGEN)
    sin_pedir = cliente.post(PASSKEYS, json={**datos, "nombre": "x"}, headers=CON_ORIGEN)
    assert sin_pedir.status_code == 409
    cliente.post(f"{PASSKEYS}/desafio", headers=APROBADOR)
    ajeno = cliente.post(PASSKEYS, json={**datos, "nombre": "x"}, headers=CON_ORIGEN)
    assert _tipo(ajeno) == "registro_desafio"


def test_spec0014_p06_el_desafio_vale_una_vez(cliente: TestClient) -> None:
    autenticador = Autenticador(-7)
    desafio = cliente.post(f"{PASSKEYS}/desafio", headers=APROBADOR).json()
    datos = {
        **autenticador.registro(de_b64url(desafio["desafio"], 64), origen=ORIGEN),
        "nombre": "x",
    }
    assert cliente.post(PASSKEYS, json=datos, headers=CON_ORIGEN).status_code == 201
    assert cliente.post(PASSKEYS, json=datos, headers=CON_ORIGEN).status_code == 409


def test_spec0014_p06_clave_que_no_calza(cliente: TestClient) -> None:
    assert _tipo(registrar(cliente, Autenticador(-7), algoritmo=-8)) == "clave"


def test_spec0014_p06_clave_debil_o_ilegible(cliente: TestClient) -> None:
    debil = rsa.generate_private_key(public_exponent=65537, key_size=1024).public_key()
    spki = debil.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    clave = base64.b64encode(spki).decode()
    assert _tipo(registrar(cliente, Autenticador(-257), clave_publica=clave)) == "clave"
    assert _tipo(registrar(cliente, Autenticador(-7), clave_publica="QUFB" * 20)) == "clave"


def test_spec0014_p06_forma_sin_reflejar(cliente: TestClient) -> None:
    marca = "N" * 50
    respuesta = registrar(cliente, Autenticador(-7), nombre=marca)
    assert respuesta.status_code == 422 and marca not in respuesta.text
    control = registrar(cliente, Autenticador(-7), nombre="con\ncontrol")
    assert control.status_code == 422


# --- permisos


def test_spec0014_solo_aprobadores(cliente: TestClient) -> None:
    for metodo, ruta in [
        ("POST", f"{PASSKEYS}/desafio"),
        ("GET", PASSKEYS),
        ("POST", PASSKEYS),
        ("DELETE", f"{PASSKEYS}/{'x' * 20}"),
    ]:
        assert cliente.request(metodo, ruta, headers=PERSONA_LECTORA).status_code == 403
        assert cliente.request(metodo, ruta).status_code == 401
    agente = {"Authorization": f"Bearer {TOKEN_SOPORTE}"}
    assert cliente.get(PASSKEYS, headers=agente).status_code == 401


def test_spec0014_escrituras_exigen_csrf(cliente: TestClient) -> None:
    sin_csrf = {"Cookie": APROBADOR["Cookie"]}
    assert cliente.post(f"{PASSKEYS}/desafio", headers=sin_csrf).status_code == 403


def test_spec0014_cada_persona_ve_lo_suyo(
    cliente: TestClient, almacen: AlmacenPasskeysMemoria
) -> None:
    """Las passkeys de otra persona no se listan ni se borran."""
    ajena = Autenticador(-7, usuario="luis")
    passkey = Passkey(ajena.id, "luis", "x", -7, ajena.spki, Passkeys(almacen).reloj())
    asyncio.run(almacen.crear(passkey, 5))
    assert cliente.get(PASSKEYS, headers=APROBADOR).json()["passkeys"] == []
    assert cliente.delete(f"{PASSKEYS}/{ajena.id}", headers=APROBADOR).status_code == 404


# --- de punta a punta: registrar, pegar en el broker y aprobar


@pytest.mark.usefixtures("modo_broker")
def test_spec0014_registrar_y_aprobar_con_esa_passkey(
    settings_prueba: Settings,
    postgres: DobleDependencia,
    tmp_path: Path,
    almacen: AlmacenPasskeysMemoria,
    modo_broker: str,
    request: pytest.FixtureRequest,
) -> None:
    """Lo que hará Alex en T24, sin navegador: registrar, copiar el bloque al broker, aprobar."""
    # SPEC-0015 (cambio intencional, T7 a T11): el broker ya no acepta la firma hecha en el
    # dashboard (RF-03). El registro pasa a la página del broker; esta prueba se retira en T16.
    if modo_broker == "aparte":
        request.applymarker(pytest.mark.xfail(strict=True, reason="SPEC-0015: se retira en T16"))
    if modo_broker != "aparte":
        pytest.skip("solo el broker aparte verifica")
    ana = Autenticador(-257, usuario="ana")
    # 1. Registrar con un dashboard sin verificación todavía.
    with armar(settings_prueba, postgres, tmp_path, almacen) as cliente:
        bloque = registrar(cliente, ana).json()["bloque"]
    # 2. El operador pega el bloque en APROBADORES_CONFIG del broker y lo reinicia.
    aprobadores = tmp_path / "aprobadores.json"
    aprobadores.write_text(
        json.dumps(
            {
                "rp_id": "localhost",
                "origenes_pagina": ["http://localhost:8000"],
                "aprobadores": [bloque],
            }
        ),
        encoding="utf-8",
    )
    api = ApiFalsa()
    with armar(
        settings_prueba, postgres, tmp_path, almacen, AlmacenMemoria(), api, aprobadores
    ) as cliente:
        soporte = {"Authorization": f"Bearer {TOKEN_SOPORTE}"}
        sesion = {
            **soporte,
            "X-AgentGuard-Sesion": cliente.post(
                "/api/v1/inyeccion/sesiones", headers=soporte
            ).json()["sesion"],
        }
        borrar = "/api/v1/secretos/acciones/github.borrar_repo"
        cuerpo = {"parametros": {"owner": "acme", "repo": "web"}}
        id_solicitud = cliente.post(borrar, json=cuerpo, headers=sesion).json()["aprobacion"]["id"]
        # 3. Aprobar con la passkey: la base la conoce (registro) y el broker también (archivo).
        desafio = cliente.post(
            f"/api/v1/aprobacion/solicitudes/{id_solicitud}/desafio", headers=APROBADOR
        ).json()
        assert desafio["credenciales"] == [ana.id]
        firma = {**ana.asercion(de_b64url(desafio["desafio"], 64)), "vence": desafio["vence"]}
        decidida = cliente.post(
            f"/api/v1/aprobacion/solicitudes/{id_solicitud}/decision",
            json={"decision": "aprobar", "firma": firma},
            headers=APROBADOR,
        )
        assert decidida.status_code == 200, decidida.text
        hecha = cliente.post(
            borrar, json=cuerpo, headers={**sesion, "X-AgentGuard-Aprobacion": id_solicitud}
        )
    assert hecha.status_code == 200, hecha.text
    assert sum(1 for p in api.recibidas if p.method == "DELETE") == 1
