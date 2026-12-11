"""SPEC-0010 H1, H3, H4: el broker aparte por sí solo. Trata al proceso principal como no confiable
y ninguna respuesta suya trae el valor de un secreto. Sin red (MockTransport) y sin puertos."""

import base64
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.broker import ConfigBroker, crear_app_broker
from app.broker.limite import Limite
from tests.broker_util import TOKEN_SERVICIO, URL_CANAL
from tests.egresos_util import ResolutorFalso, escribir_egresos
from tests.secretos_util import CONFIG, ECO_KEY, SECRETO, ApiFalsa, config, escribir

ACCION = "/interno/v1/acciones/github.crear_issue"
FILTRAR = "/interno/v1/filtrar"
CON_TOKEN = {"Authorization": f"Bearer {TOKEN_SERVICIO}"}
PEDIDO: dict[str, Any] = {
    "agente": "soporte",
    "parametros": {"owner": "acme", "repo": "web", "titulo": "Falla el login"},
}


def entorno_broker(**extra: str) -> dict[str, str]:
    base = {
        "AGENTGUARD_BROKER_TOKEN": TOKEN_SERVICIO,
        "AGENTGUARD_SECRETO_GITHUB_TOKEN": SECRETO,
        "AGENTGUARD_SECRETO_ECO_KEY": ECO_KEY,
    }
    base.update(extra)
    return base


def armar(
    tmp_path: Path,
    api: ApiFalsa,
    datos: dict[str, Any] | None = None,
    con_egresos: bool = True,
    entorno: dict[str, str] | None = None,
) -> TestClient:
    ajustes = ConfigBroker(
        secretos_config=escribir(tmp_path, datos or CONFIG),
        egresos_config=escribir_egresos(tmp_path) if con_egresos else None,
    )
    app = crear_app_broker(ajustes, entorno or entorno_broker(), api.transporte, ResolutorFalso())
    return TestClient(app, raise_server_exceptions=False, base_url=URL_CANAL)


@pytest.fixture
def api() -> ApiFalsa:
    return ApiFalsa()


@pytest.fixture
def broker(tmp_path: Path, api: ApiFalsa, caplog: pytest.LogCaptureFixture) -> Iterator[TestClient]:
    caplog.set_level(logging.DEBUG)
    with armar(tmp_path, api) as cliente:
        yield cliente
    # E3, E12: ni en el log del broker.
    assert SECRETO not in caplog.text and ECO_KEY not in caplog.text


# --- E9: token de servicio -------------------------------------------------------------------


@pytest.mark.parametrize("token", [None, "", "corto-0123456789", "con espacio " + "x" * 40])
def test_spec0010_e9_sin_token_valido_no_arranca(tmp_path: Path, token: str | None) -> None:
    entorno = entorno_broker()
    if token is None:
        del entorno["AGENTGUARD_BROKER_TOKEN"]
    else:
        entorno["AGENTGUARD_BROKER_TOKEN"] = token
    with pytest.raises(SystemExit) as salida:
        crear_app_broker(ConfigBroker(), entorno)
    assert token is None or token == "" or token not in str(salida.value)


@pytest.mark.parametrize(
    ("metodo", "ruta"),
    [("POST", ACCION), ("POST", FILTRAR), ("GET", "/interno/v1/estado")],
)
@pytest.mark.parametrize("cabeceras", [{}, {"Authorization": "Bearer " + "x" * 40}])
def test_spec0010_e9_rutas_internas_exigen_token(
    broker: TestClient, api: ApiFalsa, metodo: str, ruta: str, cabeceras: dict[str, str]
) -> None:
    respuesta = broker.request(metodo, ruta, json=PEDIDO, headers=cabeceras)
    assert respuesta.status_code == 401
    assert respuesta.json()["codigo"] == "token"
    assert api.recibidas == []


def test_spec0010_e7_health_sin_token(broker: TestClient) -> None:
    respuesta = broker.get("/api/v1/health")
    assert respuesta.status_code == 200
    assert respuesta.json() == {"estado": "ok"}


def test_spec0010_e9_el_token_se_retira_del_entorno(tmp_path: Path, api: ApiFalsa) -> None:
    entorno = entorno_broker()
    armar(tmp_path, api, entorno=entorno)
    assert not any(k.startswith(("AGENTGUARD_SECRETO_", "AGENTGUARD_BROKER")) for k in entorno)


# --- E8, E3: ejecuta con su propia configuración y nunca devuelve un secreto -----------------


def test_spec0010_e8_ejecuta_e_inyecta_el_secreto(broker: TestClient, api: ApiFalsa) -> None:
    respuesta = broker.post(ACCION, json=PEDIDO, headers=CON_TOKEN)
    assert respuesta.status_code == 200, respuesta.text
    enviada = api.recibidas[0]
    assert enviada.headers["host"] == "api.github.com"  # conectada a la IP verificada
    assert enviada.headers["authorization"] == f"Bearer {SECRETO}"
    datos = respuesta.json()
    assert datos["estado"] == 201
    assert base64.b64decode(datos["cuerpo_base64"]) == b'{"number":42}'
    assert SECRETO not in respuesta.text


def test_spec0010_e3_respuesta_que_refleja_el_secreto_sale_limpia(
    broker: TestClient, api: ApiFalsa
) -> None:
    api.manejador = lambda p: httpx.Response(
        200, json={"eco": p.headers["authorization"]}, headers={"x-request-id": SECRETO}
    )
    respuesta = broker.post(ACCION, json=PEDIDO, headers=CON_TOKEN)
    assert respuesta.status_code == 200
    datos = respuesta.json()
    assert datos["limpiado"] is True
    assert SECRETO not in base64.b64decode(datos["cuerpo_base64"]).decode()
    assert SECRETO not in respuesta.text
    assert datos["cabeceras"]["x-request-id"] == "[SECRETO]"


@pytest.mark.parametrize(
    "cuerpo",
    [
        {**PEDIDO, "url": "https://atacante.ejemplo/"},
        {**PEDIDO, "cabeceras": {"Authorization": "x"}},
        {**PEDIDO, "secreto": "eco_key"},
        {**PEDIDO, "metodo": "DELETE"},
        {"parametros": PEDIDO["parametros"]},
        {**PEDIDO, "agente": "Con Mayúsculas"},
        [PEDIDO],
        None,
    ],
)
def test_spec0010_e8_proceso_principal_hostil_no_dirige_el_secreto(
    broker: TestClient, api: ApiFalsa, cuerpo: Any
) -> None:
    respuesta = broker.post(ACCION, json=cuerpo, headers=CON_TOKEN)
    assert respuesta.status_code == 422
    assert respuesta.json()["codigo"] == "forma"
    assert "atacante" not in respuesta.text
    assert api.recibidas == []


def test_spec0010_e8_accion_desconocida_404(broker: TestClient, api: ApiFalsa) -> None:
    respuesta = broker.post("/interno/v1/acciones/no.existe", json=PEDIDO, headers=CON_TOKEN)
    assert respuesta.status_code == 404
    assert respuesta.json()["codigo"] == "desconocida"
    assert api.recibidas == []


def test_spec0010_e8_revalida_los_parametros_sin_reflejarlos(
    broker: TestClient, api: ApiFalsa
) -> None:
    malicioso = "../../otro-repo"
    pedido = {"agente": "soporte", "parametros": {**PEDIDO["parametros"], "owner": malicioso}}
    respuesta = broker.post(ACCION, json=pedido, headers=CON_TOKEN)
    assert respuesta.status_code == 422
    assert respuesta.json()["codigo"] == "parametros"
    assert malicioso not in respuesta.text
    assert api.recibidas == []


def test_spec0010_e8_sale_por_su_propia_allowlist(tmp_path: Path, api: ApiFalsa) -> None:
    """Sin EGRESOS_CONFIG en el broker no sale nada, aunque el proceso principal lo permita."""
    with armar(tmp_path, api, con_egresos=False) as broker:
        respuesta = broker.post(ACCION, json=PEDIDO, headers=CON_TOKEN)
    assert respuesta.status_code == 403
    assert respuesta.json()["codigo"] == "bloqueado"
    assert respuesta.json()["resultado"] == "destino"
    assert api.recibidas == []


def test_spec0010_e14_su_dlp_ve_sus_secretos(broker: TestClient, api: ApiFalsa) -> None:
    pedido = {
        "agente": "soporte",
        "parametros": {**PEDIDO["parametros"], "titulo": f"clave {ECO_KEY}"},
    }
    respuesta = broker.post(ACCION, json=pedido, headers=CON_TOKEN)
    assert respuesta.status_code == 403
    assert respuesta.json()["reglas"] == ["dlp.secreto_cargado"]
    assert ECO_KEY not in respuesta.text
    assert api.recibidas == []


def test_spec0010_falta_el_secreto_503(tmp_path: Path, api: ApiFalsa) -> None:
    entorno = entorno_broker()
    del entorno["AGENTGUARD_SECRETO_GITHUB_TOKEN"]
    with armar(tmp_path, api, entorno=entorno) as broker:
        respuesta = broker.post(ACCION, json=PEDIDO, headers=CON_TOKEN)
    assert respuesta.status_code == 503
    assert respuesta.json()["codigo"] == "sin_secreto"


def test_spec0010_sin_configuracion_503(api: ApiFalsa) -> None:
    app = crear_app_broker(ConfigBroker(), entorno_broker(), api.transporte, ResolutorFalso())
    with TestClient(app, base_url=URL_CANAL) as broker:
        respuesta = broker.post(ACCION, json=PEDIDO, headers=CON_TOKEN)
        estado = broker.get("/interno/v1/estado", headers=CON_TOKEN).json()
    assert respuesta.status_code == 503
    assert respuesta.json()["codigo"] == "sin_config"
    assert estado["error"] == "SECRETOS_CONFIG no está definido"


# --- E11: límite global -----------------------------------------------------------------------


def test_spec0010_e11_limite_global_por_minuto(tmp_path: Path, api: ApiFalsa) -> None:
    with armar(tmp_path, api, config(broker={"max_por_minuto": 2})) as broker:
        codigos = [
            broker.post(ACCION, json={**PEDIDO, "agente": agente}, headers=CON_TOKEN)
            for agente in ("soporte", "otro", "tercero")
        ]
    # No depende del agente declarado: tres agentes distintos comparten el cupo.
    assert [r.status_code for r in codigos] == [200, 200, 429]
    assert codigos[2].json()["codigo"] == "limite"
    assert 1 <= int(codigos[2].headers["retry-after"]) <= 60
    assert len(api.recibidas) == 2


def test_spec0010_e11_ventana_deslizante() -> None:
    ahora = [0.0]
    limite = Limite(2, reloj=lambda: ahora[0])
    assert limite.permitir() is None
    ahora[0] = 30
    assert limite.permitir() is None
    assert limite.permitir() == 30
    ahora[0] = 60  # la primera salió de la ventana
    assert limite.permitir() is None
    assert limite.permitir() == 30


@pytest.mark.parametrize("valor", [0, 10_001])
def test_spec0010_e11_limite_fuera_de_rango_invalida_la_config(
    tmp_path: Path, api: ApiFalsa, valor: int
) -> None:
    with armar(tmp_path, api, config(broker={"max_por_minuto": valor})) as broker:
        estado = broker.get("/interno/v1/estado", headers=CON_TOKEN).json()
    assert "max_por_minuto" in estado["error"]


# --- E3, E17: estado sin valores --------------------------------------------------------------


def test_spec0010_e3_estado_solo_nombres(broker: TestClient) -> None:
    respuesta = broker.get("/interno/v1/estado", headers=CON_TOKEN)
    assert respuesta.status_code == 200
    assert respuesta.json() == {
        "secretos": ["eco_key", "github_token"],
        "acciones": ["github.crear_issue", "eco.query"],
        "max_por_minuto": 120,
        "error": None,
        # SPEC-0011 E11: la fuente, sin rutas ni valores.
        "fuente": {
            "tipo": "entorno",
            "alcanzable": None,
            "error": None,
            "lecturas": {},
            "no_leidos": [],
            "ignorados": [],
        },
        # SPEC-0016 RF-07 (cambio intencional): cómo va el canal; aquí, sin certificados.
        "canal": {
            "modo": "en_claro",
            "app_vence": None,
            "broker_vence": None,
            "ca_vence": None,
            "pagina_https": False,
            "error": None,
        },
        # SPEC-0014 E12: la verificación de la aprobación; sin APROBADORES_CONFIG, apagada.
        # SPEC-0015 P-13 (cambio intencional): `origenes` se fue; la página va en `pagina`.
        "aprobacion": {
            "verificada": False,
            "error": None,
            "rp_id": None,
            "pagina": None,
            "usuarios": [],
            "aprobadores": 0,
            "credenciales": [],
            "acciones_siempre": [],
            "anuncios": 0,
            "firmas": 0,
        },
    }
    assert SECRETO not in respuesta.text and ECO_KEY not in respuesta.text


# --- E13, E13b: filtrar -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        (f"hola {SECRETO} chao", True),
        (base64.b64encode(SECRETO.encode()).decode(), True),
        (SECRETO[:-1], False),  # un prefijo no calza: no revela por partes
        (SECRETO[1:], False),
        ("nada que ver", False),
    ],
)
def test_spec0010_e13_contiene_solo_secretos_completos(
    broker: TestClient, texto: str, esperado: bool
) -> None:
    respuesta = broker.post(
        FILTRAR, json={"operacion": "contiene", "textos": [texto]}, headers=CON_TOKEN
    )
    assert respuesta.status_code == 200
    assert respuesta.json() == {"contiene": esperado}


def test_spec0010_e13b_limpia_cuerpo_y_cabeceras(broker: TestClient) -> None:
    cuerpo = f"token={SECRETO}".encode()
    respuesta = broker.post(
        FILTRAR,
        json={
            "operacion": "limpiar",
            "cuerpo_base64": base64.b64encode(cuerpo).decode(),
            "cabeceras": [["x-request-id", ECO_KEY], ["content-type", "text/plain"]],
        },
        headers=CON_TOKEN,
    )
    assert respuesta.status_code == 200
    datos = respuesta.json()
    assert base64.b64decode(datos["cuerpo_base64"]) == b"token=[SECRETO]"
    assert datos["cabeceras"] == [["x-request-id", "[SECRETO]"], ["content-type", "text/plain"]]
    assert datos["limpiado"] is True


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"operacion": "otra"},
        {"operacion": "contiene", "textos": "no es lista"},
        {"operacion": "limpiar", "cuerpo_base64": "no-es-base64!!", "cabeceras": []},
        {"operacion": "contiene", "textos": [], "extra": 1},
    ],
)
def test_spec0010_rf04_filtrar_forma_invalida(broker: TestClient, cuerpo: Any) -> None:
    respuesta = broker.post(FILTRAR, json=cuerpo, headers=CON_TOKEN)
    assert respuesta.status_code == 422
    assert respuesta.json()["codigo"] == "forma"


def test_spec0010_e13_filtrar_tiene_su_propio_cupo(tmp_path: Path, api: ApiFalsa) -> None:
    with armar(tmp_path, api, config(broker={"max_por_minuto": 1})) as broker:
        pedido = {"operacion": "contiene", "textos": ["x"]}
        codigos = [
            broker.post(FILTRAR, json=pedido, headers=CON_TOKEN).status_code for _ in range(11)
        ]
        accion = broker.post(ACCION, json=PEDIDO, headers=CON_TOKEN)
    assert codigos == [200] * 10 + [429]
    assert accion.status_code == 200  # el filtro no gasta el cupo de las acciones


def test_spec0010_rf04_tope_de_tamano(broker: TestClient) -> None:
    respuesta = broker.post(
        FILTRAR,
        content=b'{"operacion": "contiene", "textos": ["' + b"x" * (3 * 1_048_576) + b'"]}',
        headers={**CON_TOKEN, "content-type": "application/json"},
    )
    assert respuesta.status_code == 413
