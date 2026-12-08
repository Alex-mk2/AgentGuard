"""SPEC-0014 H1 (E1 a E4, E12, E13, P-08): el broker aparte exige por su cuenta la firma de quien
aprueba las acciones `siempre`. Se le habla directo, como lo haría un proceso principal
comprometido: lo que diga la base no cuenta, solo la firma."""

import json
import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.broker import ConfigBroker, crear_app_broker
from app.firma import Verificador, cargar, huella
from tests.broker_util import TOKEN_SERVICIO, URL_CANAL
from tests.egresos_util import ResolutorFalso, escribir_egresos
from tests.firma_util import Autenticador, escribir_configuracion
from tests.secretos_util import ECO_KEY, SECRETO, ApiFalsa, config, escribir

CON_TOKEN = {"Authorization": f"Bearer {TOKEN_SERVICIO}"}
BORRAR = "/interno/v1/acciones/github.borrar_repo"
VALORES = {"owner": "acme", "repo": "web"}
HUELLA = huella({"accion": "github.borrar_repo", "metodo": "DELETE", "valores": VALORES})
SOLICITUD = "solicitud-de-prueba-0123456789"


def _config() -> dict[str, Any]:
    datos = config()
    datos["acciones"] += [
        {
            "id": "github.borrar_repo",
            "metodo": "DELETE",
            "url": "https://api.github.com/repos/{owner}/{repo}",
            "parametros": {
                "owner": {"tipo": "texto", "en": "ruta", "patron": "^[A-Za-z0-9-]{1,39}$"},
                "repo": {"tipo": "texto", "en": "ruta", "patron": "^[A-Za-z0-9._-]{1,100}$"},
            },
            "secreto": "github_token",
            "inyeccion": {"cabecera": "Authorization", "formato": "Bearer {secreto}"},
            "aprobacion": "siempre",
        },
        {
            "id": "github.borrar_sin_secreto",
            "metodo": "DELETE",
            "url": "https://api.github.com/repos/{owner}/{repo}",
            "parametros": {
                "owner": {"tipo": "texto", "en": "ruta", "patron": "^[A-Za-z0-9-]{1,39}$"},
                "repo": {"tipo": "texto", "en": "ruta", "patron": "^[A-Za-z0-9._-]{1,100}$"},
            },
            "secreto": "no_cargado",
            "inyeccion": {"cabecera": "Authorization", "formato": "Bearer {secreto}"},
            "aprobacion": "siempre",
        },
        {
            "id": "github.comentar",
            "metodo": "POST",
            "url": "https://api.github.com/repos/{owner}/{repo}/issues",
            "parametros": {
                "owner": {"tipo": "texto", "en": "ruta", "patron": "^[A-Za-z0-9-]{1,39}$"},
                "repo": {"tipo": "texto", "en": "ruta"},
            },
            "secreto": "github_token",
            "inyeccion": {"cabecera": "Authorization", "formato": "Bearer {secreto}"},
            "aprobacion": "nunca",
        },
    ]
    datos["agentes"][0]["acciones"] += [
        "github.borrar_repo",
        "github.borrar_sin_secreto",
        "github.comentar",
    ]
    return datos


@pytest.fixture(scope="module")
def alex() -> Autenticador:
    return Autenticador(-7)


@pytest.fixture
def api() -> ApiFalsa:
    return ApiFalsa()


def armar(tmp_path: Path, api: ApiFalsa, aprobadores: Path | None) -> TestClient:
    ajustes = ConfigBroker(
        secretos_config=escribir(tmp_path, _config()),
        egresos_config=escribir_egresos(tmp_path),
        aprobadores_config=aprobadores,
    )
    entorno = {
        "AGENTGUARD_BROKER_TOKEN": TOKEN_SERVICIO,
        "AGENTGUARD_SECRETO_GITHUB_TOKEN": SECRETO,
        "AGENTGUARD_SECRETO_ECO_KEY": ECO_KEY,
    }
    app = crear_app_broker(ajustes, entorno, api.transporte, ResolutorFalso())
    return TestClient(app, raise_server_exceptions=False, base_url=URL_CANAL)


@pytest.fixture
def broker(
    tmp_path: Path, api: ApiFalsa, alex: Autenticador, caplog: pytest.LogCaptureFixture
) -> Iterator[TestClient]:
    caplog.set_level(logging.DEBUG)
    with armar(tmp_path, api, escribir_configuracion(tmp_path, alex)) as cliente:
        yield cliente


def _vence(minutos: int = 5) -> datetime:
    return datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=minutos)


def _pedir(
    broker: TestClient,
    firma: Any = None,
    ruta: str = BORRAR,
    agente: str = "soporte",
    parametros: dict[str, Any] | None = None,
) -> Any:
    cuerpo: dict[str, Any] = {"agente": agente, "parametros": parametros or VALORES}
    if firma is not None:
        cuerpo["aprobacion"] = json.loads(firma.model_dump_json())
    return broker.post(ruta, json=cuerpo, headers=CON_TOKEN)


def _rechazo(respuesta: Any) -> str:
    assert respuesta.status_code == 403
    cuerpo = respuesta.json()
    assert cuerpo["codigo"] == "aprobacion"
    assert cuerpo["detail"] == "Aprobación no verificada por el broker"
    motivo: str = cuerpo["motivo"]
    return motivo


# --- E4: sin archivo, nada cambia


def test_spec0014_e4_sin_archivo_nada_cambia(
    tmp_path: Path, api: ApiFalsa, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    with armar(tmp_path, api, None) as broker:
        assert _pedir(broker).status_code == 200
        estado = broker.get("/interno/v1/estado", headers=CON_TOKEN).json()["aprobacion"]
    assert len(api.recibidas) == 1
    assert estado["verificada"] is False and estado["error"] is None
    assert "Aprobación no verificada por el broker" in caplog.text


def test_spec0014_e4_archivo_invalido_niega(tmp_path: Path, api: ApiFalsa) -> None:
    ruta = tmp_path / "aprobadores.json"
    ruta.write_text("{no es json", encoding="utf-8")
    with armar(tmp_path, api, ruta) as broker:
        assert _rechazo(_pedir(broker)) == "config"
        estado = broker.get("/interno/v1/estado", headers=CON_TOKEN).json()["aprobacion"]
    assert api.recibidas == []
    assert estado["verificada"] is False and "JSON" in estado["error"]
    assert estado["acciones_siempre"] == ["github.borrar_repo", "github.borrar_sin_secreto"]


# --- E1, E2: con archivo, exige la firma


def test_spec0014_e1_principal_comprometido_sin_firma(broker: TestClient, api: ApiFalsa) -> None:
    """Lo que haría un proceso principal comprometido: pedir la acción con el token de servicio y
    parámetros válidos. Sin firma no sale nada."""
    assert _rechazo(_pedir(broker)) == "sin-firma"
    assert api.recibidas == []


# SPEC-0015 (cambio intencional): el broker ya no acepta la firma que manda el principal (RF-03).
# Las pruebas de E2 (firma válida una vez, otros parámetros, otro agente, otra acción, credencial
# desconocida, vencida, alterada) se reescribieron con la firma hecha en la página del broker en
# `test_spec0015_broker.py`.


# --- E3: las demás acciones no piden firma


@pytest.mark.parametrize(
    ("ruta", "parametros"),
    [
        (
            "/interno/v1/acciones/github.crear_issue",
            {"owner": "acme", "repo": "web", "titulo": "x"},
        ),
        ("/interno/v1/acciones/github.comentar", {"owner": "acme", "repo": "web"}),
    ],
)
def test_spec0014_e3_otras_acciones_sin_firma(
    broker: TestClient, api: ApiFalsa, ruta: str, parametros: dict[str, str]
) -> None:
    assert _pedir(broker, ruta=ruta, parametros=parametros).status_code == 200
    assert len(api.recibidas) == 1


# --- P-08: el orden


def test_spec0014_p08_sin_firma_no_revela_el_secreto(broker: TestClient) -> None:
    """Sin firma da 403 aunque falte el secreto: no se sabe si está cargado."""
    respuesta = _pedir(broker, ruta="/interno/v1/acciones/github.borrar_sin_secreto")
    assert _rechazo(respuesta) == "sin-firma"


def test_spec0014_p08_parametros_invalidos_antes(broker: TestClient) -> None:
    respuesta = _pedir(broker, parametros={"owner": "con espacio", "repo": "web"})
    assert respuesta.status_code == 422


def test_spec0014_forma_de_la_firma_sin_reflejar(broker: TestClient, alex: Autenticador) -> None:
    """SPEC-0015 (cambio intencional): el canal ya no acepta la firma (`aprobacion`); un pedido
    que la trae, o un id de solicitud con otra forma, da `422` sin reflejar el valor."""
    marca = "Z" * 6000
    firma = {**alex.asercion(b"r" * 32), "firma": marca}
    for extra in ({"aprobacion": firma}, {"solicitud": marca}):
        cuerpo = {"agente": "soporte", "parametros": VALORES, **extra}
        respuesta = broker.post(BORRAR, json=cuerpo, headers=CON_TOKEN)
        assert respuesta.status_code == 422
        assert marca not in respuesta.text


# --- E12, E13, RF-05: estado y log


def test_spec0014_e12_estado_sin_claves(broker: TestClient, alex: Autenticador) -> None:
    estado = broker.get("/interno/v1/estado", headers=CON_TOKEN).json()["aprobacion"]
    assert estado["verificada"] is True and estado["aprobadores"] == 1
    assert estado["credenciales"] == [alex.id]
    assert estado["rp_id"] == "localhost" and estado["pagina"] == "http://localhost:8000"
    assert estado["acciones_siempre"] == ["github.borrar_repo", "github.borrar_sin_secreto"]
    assert alex.credencial()["clave_publica"] not in json.dumps(estado)


# SPEC-0015 (cambio intencional): RF-05 y la latencia de la verificación se prueban con la firma
# en la página (`test_spec0015_broker.py`); por el canal ya no llega ninguna aserción.


def test_spec0014_t21_el_ejemplo_carga() -> None:
    """`config/aprobadores.ejemplo.json` (el del CI, P-10) es válido: con él, el broker informa la
    verificación activa. Su credencial no la tiene nadie (la clave privada se descartó).
    SPEC-0015 P-08 (cambio intencional): `origenes` pasó a `origenes_pagina`, la página del
    broker."""
    ejemplo = Path(__file__).resolve().parents[2] / "config" / "aprobadores.ejemplo.json"
    aprobadores = cargar(ejemplo)
    assert aprobadores.rp_id == "localhost"
    assert aprobadores.origenes_pagina == ("http://localhost:8002",)
    assert len(aprobadores.credenciales) == 1
    assert {c.usuario for c in aprobadores.credenciales.values()} == {"aprobador"}
    verificador = Verificador(aprobadores)
    assert verificador.estado(["github.borrar_repo"]).verificada
