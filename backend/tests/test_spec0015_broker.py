"""SPEC-0015 en el broker (E1, E3 a E5, E8, E9, E11, E12; P-01 a P-05, P-09 a P-11; RF-01 a
RF-07): el canal anuncia y consume, la página muestra y firma, y cada puerto sirve solo lo suyo.

Un solo `TestClient` habla con los dos sockets por la URL: el canal en `:8001` (con token, como lo
haría un proceso principal comprometido) y la página en `:8002` (como el navegador de la persona).
El despacho reparte por `scope["server"]`, que el cliente de pruebas arma con el puerto de la URL.
"""

import json
import logging
import statistics
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient

from app import arranque
from app.broker import ConfigBroker, Despacho, crear_app_broker
from app.broker.pagina import CSP, POR_MINUTO
from app.firma import Anuncios, DesafioRegistro, Verificador, cargar, huella
from tests.broker_util import TOKEN_SERVICIO
from tests.egresos_util import ResolutorFalso, escribir_egresos
from tests.firma_util import ORIGEN, ORIGEN_PAGINA, Autenticador, escribir_configuracion
from tests.secretos_util import ECO_KEY, SECRETO, ApiFalsa, escribir
from tests.test_spec0014_broker import _config as config_spec0014

CANAL = "http://broker-prueba:8001"
PAGINA = ORIGEN_PAGINA  # http://localhost:8002
CON_TOKEN = {"Authorization": f"Bearer {TOKEN_SERVICIO}"}
DESDE_LA_PAGINA = {"Origin": ORIGEN_PAGINA}
ACCION = "github.borrar_repo"
VALORES = {"owner": "acme", "repo": "web"}
OTROS = {"owner": "acme", "repo": "produccion"}
SOLICITUD = "solicitud-de-prueba-0123456789"
OTRA = "otra-solicitud-de-prueba-0123456789"
HTML = "<!doctype html><title>Firma</title><script type=module src=/assets/app-1a2b.js></script>"


def _config() -> dict[str, Any]:
    """La de SPEC-0014 más una `siempre` con texto libre en el cuerpo (E3: va como texto)."""
    datos = config_spec0014()
    datos["acciones"].append(
        {
            "id": "notas.publicar",
            "descripcion": "Publica una nota en el tablero",
            "metodo": "POST",
            "url": "https://api.github.com/notas",
            "parametros": {"texto": {"tipo": "texto", "en": "cuerpo", "max_largo": 5000}},
            "secreto": "github_token",
            "inyeccion": {"cabecera": "Authorization", "formato": "Bearer {secreto}"},
            "aprobacion": "siempre",
        }
    )
    datos["agentes"][0]["acciones"].append("notas.publicar")
    return datos


@pytest.fixture(scope="module")
def alex() -> Autenticador:
    return Autenticador(-7, usuario="alex")


@pytest.fixture
def api() -> ApiFalsa:
    return ApiFalsa()


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    """El build de la página, con un archivo «privado» al lado para probar rutas."""
    carpeta = tmp_path / "dist-firma"
    (carpeta / "assets").mkdir(parents=True)
    (carpeta / "firma.html").write_text(HTML, encoding="utf-8")
    (carpeta / "assets" / "app-1a2b.js").write_text("console.log('firma')", encoding="utf-8")
    (carpeta / "assets" / ".oculto.js").write_text("no", encoding="utf-8")
    (carpeta / "assets" / "notas.txt").write_text("no", encoding="utf-8")
    (tmp_path / "privado.js").write_text("SECRETO-DEL-DISCO", encoding="utf-8")
    return carpeta


def armar(
    tmp_path: Path, api: ApiFalsa, aprobadores: Path | None, dist: Path | None = None
) -> Despacho:
    ajustes = ConfigBroker(
        secretos_config=escribir(tmp_path, _config()),
        egresos_config=escribir_egresos(tmp_path),
        aprobadores_config=aprobadores,
        firma_dist=dist or tmp_path / "sin-build",
    )
    entorno = {
        "AGENTGUARD_BROKER_TOKEN": TOKEN_SERVICIO,
        "AGENTGUARD_SECRETO_GITHUB_TOKEN": SECRETO,
        "AGENTGUARD_SECRETO_ECO_KEY": ECO_KEY,
    }
    return crear_app_broker(ajustes, entorno, api.transporte, ResolutorFalso())


@pytest.fixture
def despacho(tmp_path: Path, api: ApiFalsa, alex: Autenticador, dist: Path) -> Despacho:
    return armar(
        tmp_path, api, escribir_configuracion(tmp_path, alex, origenes=(ORIGEN_PAGINA,)), dist
    )


@pytest.fixture
def broker(despacho: Despacho, caplog: pytest.LogCaptureFixture) -> Iterator[TestClient]:
    caplog.set_level(logging.DEBUG)
    with TestClient(despacho, raise_server_exceptions=False) as cliente:
        yield cliente


def _vence(minutos: int = 20) -> str:
    return (datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=minutos)).isoformat()


def _anunciar(
    broker: TestClient,
    solicitud: str = SOLICITUD,
    parametros: dict[str, Any] | None = None,
    agente: str = "soporte",
    accion: str = ACCION,
    vence: str | None = None,
) -> Any:
    cuerpo = {
        "solicitud": solicitud,
        "agente": agente,
        "parametros": VALORES if parametros is None else parametros,
        "vence": vence or _vence(),
    }
    return broker.post(f"{CANAL}/interno/v1/anuncios/{accion}", json=cuerpo, headers=CON_TOKEN)


def _ver(broker: TestClient, solicitud: str = SOLICITUD) -> Any:
    return broker.get(f"{PAGINA}/pagina/v1/solicitudes/{solicitud}")


def _firmar(
    broker: TestClient,
    autenticador: Autenticador,
    solicitud: str = SOLICITUD,
    origen: str = ORIGEN_PAGINA,
    **alterar: Any,
) -> Any:
    desafio = _ver(broker, solicitud).json()["desafio"]
    asercion = autenticador.firmar_en(desafio, origen=origen, **alterar)
    return broker.post(
        f"{PAGINA}/pagina/v1/solicitudes/{solicitud}/firma",
        json=asercion.model_dump(),
        headers=DESDE_LA_PAGINA,
    )


def _ejecutar(
    broker: TestClient,
    solicitud: str | None = SOLICITUD,
    parametros: dict[str, Any] | None = None,
    agente: str = "soporte",
    accion: str = ACCION,
) -> Any:
    cuerpo: dict[str, Any] = {"agente": agente, "parametros": parametros or VALORES}
    if solicitud is not None:
        cuerpo["solicitud"] = solicitud
    return broker.post(f"{CANAL}/interno/v1/acciones/{accion}", json=cuerpo, headers=CON_TOKEN)


def _motivo(respuesta: Any) -> str:
    assert respuesta.status_code == 403, respuesta.text
    cuerpo = respuesta.json()
    assert cuerpo["codigo"] == "aprobacion"
    motivo: str = cuerpo["motivo"]
    return motivo


def _auditoria(caplog: pytest.LogCaptureFixture) -> list[dict[str, Any]]:
    return [
        json.loads(r.getMessage())
        for r in caplog.records
        if r.name == "agentguard.broker.auditoria"
    ]


# --- E1, P-03: el anuncio por el canal


def test_spec0015_e1_anuncio_feliz_y_duplicado(broker: TestClient) -> None:
    vence = _vence()
    nuevo = _anunciar(broker, vence=vence)
    assert nuevo.status_code == 201 and nuevo.json() == {"nuevo": True}
    igual = _anunciar(broker, vence=vence)
    assert igual.status_code == 200 and igual.json() == {"nuevo": False}
    estado = broker.get(f"{CANAL}/interno/v1/anuncios/{SOLICITUD}", headers=CON_TOKEN)
    assert estado.json() == {"conocida": True, "firmante": None}


def test_spec0015_e1_anuncio_distinto_conserva_el_primero(broker: TestClient) -> None:
    vence = _vence()
    assert _anunciar(broker, vence=vence).status_code == 201
    distinto = _anunciar(broker, parametros=OTROS, vence=vence)
    assert distinto.status_code == 409 and distinto.json()["codigo"] == "anuncio_distinto"
    assert _ver(broker).json()["parametros"] == VALORES


@pytest.mark.parametrize(
    ("accion", "parametros", "estado", "codigo"),
    [
        ("github.no_existe", VALORES, 404, "desconocida"),
        ("github.comentar", VALORES, 422, "no_siempre"),
        ("github.crear_issue", {**VALORES, "titulo": "x"}, 422, "no_siempre"),
        (ACCION, {"owner": "con espacio", "repo": "web"}, 422, "parametros"),
        (ACCION, {**VALORES, "extra": "x"}, 422, "parametros"),
    ],
)
def test_spec0015_e1_anuncio_invalido_no_se_guarda(
    broker: TestClient,
    caplog: pytest.LogCaptureFixture,
    accion: str,
    parametros: dict[str, Any],
    estado: int,
    codigo: str,
) -> None:
    respuesta = _anunciar(broker, accion=accion, parametros=parametros)
    assert respuesta.status_code == estado and respuesta.json()["codigo"] == codigo
    assert "con espacio" not in respuesta.text
    assert _ver(broker).status_code == 404
    # E12: cada anuncio rechazado queda en la auditoría, sin los parámetros.
    assert any(r["resultado"].startswith("anuncio-") for r in _auditoria(caplog))
    assert "con espacio" not in caplog.text


def test_spec0015_e1_anuncio_vencido(broker: TestClient) -> None:
    respuesta = _anunciar(broker, vence=_vence(-5))
    assert respuesta.status_code == 422 and respuesta.json()["codigo"] == "vencido"


def test_spec0015_p03_tope_429(broker: TestClient, despacho: Despacho) -> None:
    anuncios: Anuncios = despacho.state.anuncios
    anuncios.max_por_agente = 1
    assert _anunciar(broker).status_code == 201
    respuesta = _anunciar(broker, solicitud=OTRA)
    assert respuesta.status_code == 429 and respuesta.json()["codigo"] == "limite"


@pytest.mark.parametrize(
    "cuerpo",
    [
        None,
        {"solicitud": "corta", "agente": "soporte", "parametros": {}, "vence": "2026-12-07T00:00Z"},
        {"solicitud": SOLICITUD, "agente": "soporte", "parametros": {}, "vence": "2026-12-07"},
        {"solicitud": SOLICITUD, "agente": "soporte", "vence": "2026-12-07T10:00:00", "x": 1},
    ],
)
def test_spec0015_e1_anuncio_forma_invalida_sin_reflejar(broker: TestClient, cuerpo: Any) -> None:
    respuesta = broker.post(f"{CANAL}/interno/v1/anuncios/{ACCION}", json=cuerpo, headers=CON_TOKEN)
    assert respuesta.status_code == 422 and respuesta.json()["codigo"] == "forma"
    assert "corta" not in respuesta.text


def test_spec0015_e1_anuncio_exige_token(broker: TestClient) -> None:
    respuesta = broker.post(f"{CANAL}/interno/v1/anuncios/{ACCION}", json={})
    assert respuesta.status_code == 401
    assert broker.get(f"{CANAL}/interno/v1/anuncios/{SOLICITUD}").status_code == 401


def test_spec0015_e1_sin_archivo_no_hay_anuncios(tmp_path: Path, api: ApiFalsa, dist: Path) -> None:
    with TestClient(armar(tmp_path, api, None, dist)) as broker:
        respuesta = _anunciar(broker)
        pagina = _ver(broker)
    assert respuesta.status_code == 403 and respuesta.json()["motivo"] == "config"
    assert pagina.status_code == 503


def test_spec0015_p08_archivo_de_spec0014_niega(tmp_path: Path, api: ApiFalsa, dist: Path) -> None:
    ruta = tmp_path / "aprobadores.json"
    ruta.write_text(
        json.dumps({"rp_id": "localhost", "origenes": [ORIGEN], "aprobadores": []}),
        encoding="utf-8",
    )
    with TestClient(armar(tmp_path, api, ruta, dist)) as broker:
        assert _anunciar(broker).json()["motivo"] == "config"
        assert _motivo(_ejecutar(broker)) == "config"
        estado = broker.get(f"{CANAL}/interno/v1/estado", headers=CON_TOKEN).json()
    assert "origenes_pagina" in estado["aprobacion"]["error"]


# --- E3, E4, E5: la página


def test_spec0015_e3_la_pagina_muestra_lo_anunciado(broker: TestClient, alex: Autenticador) -> None:
    texto = "<img src=x onerror=alert(1)>\u200b nota"
    assert (
        _anunciar(broker, accion="notas.publicar", parametros={"texto": texto}).status_code == 201
    )
    respuesta = _ver(broker)
    assert respuesta.status_code == 200
    # Datos como JSON (la página los inserta como texto, P-12), nunca como HTML.
    assert respuesta.headers["content-type"] == "application/json"
    assert respuesta.headers["x-content-type-options"] == "nosniff"
    vista = respuesta.json()
    assert vista["parametros"] == {"texto": texto}
    assert vista["accion"] == "notas.publicar" and vista["agente"] == "soporte"
    assert vista["descripcion"] == "Publica una nota en el tablero"
    assert (vista["metodo"], vista["host"]) == ("POST", "api.github.com")
    assert vista["rp_id"] == "localhost" and vista["credenciales"] == [alex.id]
    assert vista["firmante"] is None and vista["desafio"]


@pytest.mark.parametrize("solicitud", [OTRA, "corta", "a" * 100, "con%20espacio"])
def test_spec0015_rf05_desconocida_mismo_404(broker: TestClient, solicitud: str) -> None:
    respuesta = _ver(broker, solicitud)
    assert respuesta.status_code == 404
    assert respuesta.json()["codigo"] == "desconocida"
    assert solicitud not in respuesta.text


def test_spec0015_e4_firma_en_la_pagina(
    broker: TestClient, alex: Autenticador, caplog: pytest.LogCaptureFixture
) -> None:
    _anunciar(broker)
    respuesta = _firmar(broker, alex)
    assert respuesta.status_code == 200 and respuesta.json() == {"usuario": "alex"}
    assert _ver(broker).json()["firmante"] == "alex"
    estado = broker.get(f"{CANAL}/interno/v1/anuncios/{SOLICITUD}", headers=CON_TOKEN)
    assert estado.json() == {"conocida": True, "firmante": "alex"}
    # E12: la firma aceptada, con su usuario y sin la aserción.
    registro = next(r for r in _auditoria(caplog) if r.get("pagina") == "firma")
    assert registro == {
        "pagina": "firma",
        "resultado": "aceptada",
        "aprobador": "alex",
        "agente": "soporte",
        "accion": ACCION,
    }
    # Ya firmada: 409.
    segunda = _firmar(broker, alex)
    assert segunda.status_code == 409 and segunda.json()["codigo"] == "ya_firmada"


@pytest.mark.parametrize(
    ("alterar", "motivo"),
    [
        ({"origen": ORIGEN}, "origen"),  # E5: la firma hecha en el dashboard
        ({"origen": "https://broker-falso.example"}, "origen"),
        ({"romper_firma": True}, "firma"),
    ],
)
def test_spec0015_e5_firma_rechazada(
    broker: TestClient,
    alex: Autenticador,
    caplog: pytest.LogCaptureFixture,
    alterar: dict[str, Any],
    motivo: str,
) -> None:
    _anunciar(broker)
    respuesta = _firmar(broker, alex, **alterar)
    assert respuesta.status_code == 403
    assert respuesta.json() == {
        "detail": "La firma no verifica",
        "codigo": "firma",
        "motivo": motivo,
    }
    assert _ver(broker).json()["firmante"] is None  # un rechazo no gasta nada
    assert {"pagina": "firma", "resultado": "rechazada", "motivo": motivo} in _auditoria(caplog)


def test_spec0015_e5_credencial_que_el_broker_no_conoce(broker: TestClient) -> None:
    _anunciar(broker)
    respuesta = _firmar(broker, Autenticador(-7, usuario="intruso"))
    assert respuesta.status_code == 403 and respuesta.json()["motivo"] == "credencial"


def test_spec0015_e4_firma_de_una_desconocida(broker: TestClient, alex: Autenticador) -> None:
    _anunciar(broker)
    desafio = _ver(broker).json()["desafio"]
    respuesta = broker.post(
        f"{PAGINA}/pagina/v1/solicitudes/{OTRA}/firma",
        json=alex.firmar_en(desafio).model_dump(),
        headers=DESDE_LA_PAGINA,
    )
    assert respuesta.status_code == 404


def test_spec0015_rf06_forma_de_la_firma_sin_reflejar(broker: TestClient) -> None:
    _anunciar(broker)
    marca = "Z" * 3000
    cuerpo = {"credencial": marca, "autenticador": "a", "cliente": "b", "firma": "c"}
    respuesta = broker.post(
        f"{PAGINA}/pagina/v1/solicitudes/{SOLICITUD}/firma", json=cuerpo, headers=DESDE_LA_PAGINA
    )
    assert respuesta.status_code == 422 and marca not in respuesta.text


# --- P-11: cabeceras, Origin, Content-Type y límite


@pytest.mark.parametrize("ruta", ["/firmar", "/registro", "/assets/app-1a2b.js", "/no-existe"])
def test_spec0015_p11_cabeceras_de_la_pagina(broker: TestClient, ruta: str) -> None:
    respuesta = broker.get(f"{PAGINA}{ruta}")
    assert respuesta.headers["content-security-policy"] == CSP
    assert "frame-ancestors 'none'" in CSP and "'unsafe-inline'" not in CSP
    assert respuesta.headers["x-frame-options"] == "DENY"
    assert respuesta.headers["referrer-policy"] == "no-referrer"
    assert respuesta.headers["cross-origin-opener-policy"] == "same-origin"
    assert respuesta.headers["x-content-type-options"] == "nosniff"


def test_spec0015_p11_la_api_no_se_guarda(broker: TestClient) -> None:
    _anunciar(broker)
    assert _ver(broker).headers["cache-control"] == "no-store"
    assert _ver(broker, OTRA).headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    ("cabeceras", "estado", "codigo"),
    [
        ({"Origin": ORIGEN}, 403, "origen"),  # el dashboard no puede ni intentarlo
        ({"Origin": "https://otro.example"}, 403, "origen"),
        ({}, 403, "origen"),
        ({"Origin": ORIGEN_PAGINA, "Content-Type": "text/plain"}, 415, "tipo"),
        (
            {"Origin": ORIGEN_PAGINA, "Content-Type": "application/x-www-form-urlencoded"},
            415,
            "tipo",
        ),
    ],
)
def test_spec0015_p11_post_exige_origen_y_json(
    broker: TestClient, alex: Autenticador, cabeceras: dict[str, str], estado: int, codigo: str
) -> None:
    _anunciar(broker)
    asercion = alex.firmar_en(_ver(broker).json()["desafio"])
    cuerpo = json.dumps(asercion.model_dump())
    tipo = {"Content-Type": "application/json"}
    for ruta in (f"solicitudes/{SOLICITUD}/firma", "registro/desafio", "registro"):
        respuesta = broker.post(
            f"{PAGINA}/pagina/v1/{ruta}", content=cuerpo, headers={**tipo, **cabeceras}
        )
        assert respuesta.status_code == estado and respuesta.json()["codigo"] == codigo
    assert _ver(broker).json()["firmante"] is None


def test_spec0015_p11_limite_por_minuto(broker: TestClient) -> None:
    for _ in range(POR_MINUTO):
        assert _ver(broker).status_code == 404
    respuesta = _ver(broker)
    assert respuesta.status_code == 429 and int(respuesta.headers["retry-after"]) >= 1
    # El canal tiene su propio límite: anunciar sigue funcionando.
    assert _anunciar(broker).status_code == 201


# --- P-10: los archivos del build


def test_spec0015_p10_sirve_la_pagina_y_sus_assets(broker: TestClient) -> None:
    for ruta in ("/firmar", "/registro"):
        respuesta = broker.get(f"{PAGINA}{ruta}")
        assert respuesta.status_code == 200 and respuesta.text == HTML
        assert respuesta.headers["content-type"] == "text/html; charset=utf-8"
        assert respuesta.headers["cache-control"] == "no-cache"  # nunca un HTML viejo
    script = broker.get(f"{PAGINA}/assets/app-1a2b.js")
    assert script.status_code == 200 and script.headers["content-type"].startswith(
        "text/javascript"
    )


@pytest.mark.parametrize(
    "ruta",
    [
        "/assets/../privado.js",
        "/assets/..%2F..%2Fprivado.js",
        "/assets/%2e%2e%2fprivado.js",
        "/assets/.oculto.js",
        "/assets/notas.txt",
        "/assets/no-existe.js",
        "/firma.html",
        "/",
        "/assets/",
    ],
)
def test_spec0015_p10_estaticos_sin_rutas(broker: TestClient, ruta: str) -> None:
    respuesta = broker.get(f"{PAGINA}{ruta}")
    assert respuesta.status_code in (404, 405)
    assert "SECRETO-DEL-DISCO" not in respuesta.text


def test_spec0015_p10_sin_build_503(tmp_path: Path, api: ApiFalsa, alex: Autenticador) -> None:
    aprobadores = escribir_configuracion(tmp_path, alex, origenes=(ORIGEN_PAGINA,))
    with TestClient(armar(tmp_path, api, aprobadores)) as broker:
        assert broker.get(f"{PAGINA}/firmar").status_code == 503


# --- P-01, RF-01: cada puerto sirve solo lo suyo


@pytest.mark.parametrize(
    ("metodo", "url"),
    [
        ("GET", f"{PAGINA}/interno/v1/estado"),
        ("POST", f"{PAGINA}/interno/v1/acciones/{ACCION}"),
        ("POST", f"{PAGINA}/interno/v1/anuncios/{ACCION}"),
        ("GET", f"{PAGINA}/api/v1/health"),
        ("GET", f"{CANAL}/pagina/v1/solicitudes/{SOLICITUD}"),
        ("GET", f"{CANAL}/firmar"),
        ("GET", f"{CANAL}/assets/app-1a2b.js"),
        ("GET", "http://localhost:9999/interno/v1/estado"),
        ("GET", "http://localhost:9999/firmar"),
    ],
)
def test_spec0015_rf01_puertos_cruzados_404(broker: TestClient, metodo: str, url: str) -> None:
    _anunciar(broker)
    respuesta = broker.request(metodo, url, headers=CON_TOKEN, json={})
    assert respuesta.status_code == 404
    assert "soporte" not in respuesta.text and "secretos" not in respuesta.text


def test_spec0015_p01_puertos_iguales_no_arranca(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="distintos"):
        crear_app_broker(
            ConfigBroker(port=8001, firma_puerto=8001),
            {"AGENTGUARD_BROKER_TOKEN": TOKEN_SERVICIO},
        )


def test_spec0015_p01_puertos_del_arranque(monkeypatch: pytest.MonkeyPatch) -> None:
    extra = [("FIRMA_PUERTO", 8002)]
    assert arranque.puertos(8001, extra, {}) == [8001, 8002]
    assert arranque.puertos(8001, extra, {"PORT": "9001", "FIRMA_PUERTO": "9002"}) == [9001, 9002]
    with pytest.raises(SystemExit, match="distintos"):
        arranque.puertos(8001, extra, {"FIRMA_PUERTO": "8001"})
    with pytest.raises(SystemExit, match="FIRMA_PUERTO"):
        arranque.puertos(8001, extra, {"FIRMA_PUERTO": "70000"})
    # Sin red: un socket por puerto, todos en el mismo servidor.
    abiertos: list[int] = []
    servidos: list[Any] = []

    def abrir(configuracion: uvicorn.Config) -> Any:
        abiertos.append(configuracion.port)
        return f"socket-{configuracion.port}"

    def correr(_: uvicorn.Server, sockets: Any = None) -> None:
        servidos.append(sockets)

    monkeypatch.setattr(uvicorn.Config, "bind_socket", abrir)
    monkeypatch.setattr(uvicorn.Server, "run", correr)
    arranque.servir("app.broker:crear_app_broker", [8001, 8002])
    assert abiertos == [8001, 8002] and servidos == [["socket-8001", "socket-8002"]]
    arranque.servir("app.main:crear_app", [8000])
    assert servidos[-1] is None and abiertos == [8001, 8002]


# --- E8, P-05: ejecutar consume el anuncio firmado


def test_spec0015_e8_firmada_en_la_pagina_ejecuta_una_vez(
    broker: TestClient, api: ApiFalsa, alex: Autenticador, caplog: pytest.LogCaptureFixture
) -> None:
    _anunciar(broker)
    _firmar(broker, alex)
    assert _ejecutar(broker).status_code == 200
    assert len(api.recibidas) == 1 and api.recibidas[0].method == "DELETE"
    registro = next(r for r in _auditoria(caplog) if r.get("aprobador") and "pagina" not in r)
    assert registro["aprobador"] == "alex" and registro["accion"] == ACCION
    assert _motivo(_ejecutar(broker)) == "usada"
    assert _ver(broker).status_code == 404  # usada: la página ya no la ofrece
    assert len(api.recibidas) == 1


@pytest.mark.parametrize(
    ("solicitud", "parametros", "agente", "motivo"),
    [
        (None, VALORES, "soporte", "sin-firma"),  # E8: el principal no manda el id
        (OTRA, VALORES, "soporte", "desconocida"),
        (SOLICITUD, OTROS, "soporte", "desafio"),  # otros parámetros que los firmados
        (SOLICITUD, VALORES, "investigador", "desafio"),  # otro agente
    ],
)
def test_spec0015_e8_ejecutar_rechazado(
    broker: TestClient,
    api: ApiFalsa,
    alex: Autenticador,
    solicitud: str | None,
    parametros: dict[str, str],
    agente: str,
    motivo: str,
) -> None:
    _anunciar(broker)
    _firmar(broker, alex)
    assert _motivo(_ejecutar(broker, solicitud, parametros, agente)) == motivo
    assert api.recibidas == []
    assert _ejecutar(broker).status_code == 200  # el rechazo no gastó la firma


def test_spec0015_e8_anunciada_sin_firmar(broker: TestClient, api: ApiFalsa) -> None:
    _anunciar(broker)
    assert _motivo(_ejecutar(broker)) == "sin-firma"
    assert api.recibidas == []


def test_spec0015_e8_vencida(
    broker: TestClient, despacho: Despacho, api: ApiFalsa, alex: Autenticador
) -> None:
    _anunciar(broker, vence=_vence(2))
    _firmar(broker, alex)
    anuncios: Anuncios = despacho.state.anuncios
    anuncios.reloj = lambda: datetime.now(UTC) + timedelta(minutes=4)
    assert _motivo(_ejecutar(broker)) == "vencida"
    assert api.recibidas == []


def test_spec0015_e8_otras_acciones_ignoran_el_id(broker: TestClient, api: ApiFalsa) -> None:
    parametros = {**VALORES, "titulo": "x"}
    respuesta = _ejecutar(broker, OTRA, parametros, accion="github.crear_issue")
    assert respuesta.status_code == 200 and len(api.recibidas) == 1


# --- RF-07: engaño en vivo


def test_spec0015_rf07_engano_en_vivo(
    broker: TestClient, api: ApiFalsa, alex: Autenticador
) -> None:
    """El principal comprometido le muestra A a la persona en el dashboard y le anuncia B al
    broker. La página muestra B; la firma hecha en el dashboard no vale, y una firma de B no
    ejecuta A."""
    a, b = VALORES, OTROS
    _anunciar(broker, parametros=b)
    assert _ver(broker).json()["parametros"] == b  # la página dice la verdad
    # El dashboard pide firmar «A» con el desafío del anuncio: otro origen.
    assert _firmar(broker, alex, origen=ORIGEN).json()["motivo"] == "origen"
    assert _motivo(_ejecutar(broker, parametros=b)) == "sin-firma"
    # La persona firma B en la página; el principal intenta ejecutar A con ese id.
    assert _firmar(broker, alex).status_code == 200
    assert _motivo(_ejecutar(broker, parametros=a)) == "desafio"
    assert api.recibidas == []
    # Solo B, lo que la persona vio y firmó.
    assert _ejecutar(broker, parametros=b).status_code == 200
    assert api.recibidas[0].url.path == "/repos/acme/produccion"


# --- E9, P-09: el registro en la página


def _desafio_registro(
    broker: TestClient, usuario: str = "ana", nombre: str = "Windows Hello"
) -> Any:
    return broker.post(
        f"{PAGINA}/pagina/v1/registro/desafio",
        json={"usuario": usuario, "nombre": nombre},
        headers=DESDE_LA_PAGINA,
    )


def _registrar(broker: TestClient, cuerpo: dict[str, Any]) -> Any:
    return broker.post(f"{PAGINA}/pagina/v1/registro", json=cuerpo, headers=DESDE_LA_PAGINA)


def test_spec0015_e9_registro_feliz(
    broker: TestClient, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    ana = Autenticador(-257, usuario="ana")
    desafio = _desafio_registro(broker)
    assert desafio.status_code == 200
    reto = DesafioRegistro.model_validate(desafio.json())
    assert reto.rp_id == "localhost" and reto.usuario == "ana"
    respuesta = _registrar(broker, ana.registro_en(reto))
    assert respuesta.status_code == 200
    bloque = respuesta.json()["bloque"]
    assert bloque["usuario"] == "ana"
    assert bloque["credenciales"][0]["id"] == ana.id
    assert bloque["credenciales"][0]["nombre"] == "Windows Hello"
    # El bloque carga tal cual en `APROBADORES_CONFIG`.
    ruta = tmp_path / "con-ana.json"
    ruta.write_text(
        json.dumps({"rp_id": "localhost", "origenes_pagina": [PAGINA], "aprobadores": [bloque]}),
        encoding="utf-8",
    )
    assert cargar(ruta).usuarios == ["ana"]
    # E12 sin la clave; el desafío vale una vez.
    assert {"pagina": "registro", "resultado": "aceptado", "usuario": "ana"} in _auditoria(caplog)
    assert bloque["credenciales"][0]["clave_publica"] not in caplog.text
    assert _registrar(broker, ana.registro_en(reto)).status_code == 404


@pytest.mark.parametrize(
    ("origen", "tipo", "motivo"),
    [(ORIGEN, "webauthn.create", "origen"), (PAGINA, "webauthn.get", "registro")],
)
def test_spec0015_e9_registro_rechazado(
    broker: TestClient, origen: str, tipo: str, motivo: str
) -> None:
    ana = Autenticador(-7, usuario="ana")
    reto = DesafioRegistro.model_validate(_desafio_registro(broker).json())
    respuesta = _registrar(broker, ana.registro_en(reto, origen=origen, tipo=tipo))
    assert respuesta.status_code == 403 and respuesta.json()["motivo"] == motivo


@pytest.mark.parametrize(
    ("usuario", "nombre", "estado", "codigo"),
    [
        ("ana", "con\u200bMARCA", 422, "nombre"),
        ("ana", "salto\nMARCA", 422, "nombre"),
        ("Ana Mayúscula", "x", 422, "forma"),
        ("ana", "x" * 41, 422, "forma"),
    ],
)
def test_spec0015_e9_desafio_de_registro_invalido(
    broker: TestClient, usuario: str, nombre: str, estado: int, codigo: str
) -> None:
    respuesta = _desafio_registro(broker, usuario, nombre)
    assert respuesta.status_code == estado and respuesta.json()["codigo"] == codigo
    assert "Mayúscula" not in respuesta.text and "MARCA" not in respuesta.text


# --- E11: estado


def test_spec0015_e11_estado_con_la_pagina_y_contadores(
    broker: TestClient, alex: Autenticador
) -> None:
    _anunciar(broker)
    _anunciar(broker, solicitud=OTRA)
    _firmar(broker, alex)
    estado = broker.get(f"{CANAL}/interno/v1/estado", headers=CON_TOKEN).json()["aprobacion"]
    assert estado["pagina"] == PAGINA and estado["usuarios"] == ["alex"]
    assert (estado["anuncios"], estado["firmas"]) == (2, 1)
    assert "acme" not in json.dumps(estado)  # nunca parámetros


# --- RF-06: nada de la aserción en el log


def test_spec0015_rf06_la_asercion_no_va_al_log(
    broker: TestClient, alex: Autenticador, caplog: pytest.LogCaptureFixture
) -> None:
    _anunciar(broker)
    desafio = _ver(broker).json()["desafio"]
    for asercion in (alex.firmar_en(desafio, origen=ORIGEN), alex.firmar_en(desafio)):
        broker.post(
            f"{PAGINA}/pagina/v1/solicitudes/{SOLICITUD}/firma",
            json=asercion.model_dump(),
            headers=DESDE_LA_PAGINA,
        )
        for valor in (asercion.firma, asercion.cliente, asercion.autenticador):
            assert valor not in caplog.text
    assert SOLICITUD not in caplog.text and desafio not in caplog.text


# --- criterio de éxito: latencia (antes en SPEC-0014, ahora con la firma en la página)


@pytest.mark.parametrize("algoritmo", [-7, -257])
def test_spec0015_latencia_de_firmar_y_consumir(tmp_path: Path, algoritmo: int) -> None:
    """Menos de 5 ms (p50) por firma verificada más su consumo. RS256 es el de Windows Hello."""
    autenticador = Autenticador(algoritmo)
    ruta = escribir_configuracion(tmp_path, autenticador, origenes=(ORIGEN_PAGINA,))
    anuncios = Anuncios(Verificador(cargar(ruta)))
    vence = datetime.now(UTC) + timedelta(minutes=20)
    valores = {"owner": "acme", "repo": "web"}
    accion = {"accion": ACCION, "metodo": "DELETE", "valores": valores}
    tiempos = []
    for i in range(30):
        solicitud = f"solicitud-{i:024d}"
        anuncios.anunciar(solicitud, "soporte", ACCION, "DELETE", valores, vence)
        asercion = autenticador.firmar_en(anuncios.vista(solicitud).desafio)
        inicio = time.perf_counter()
        anuncios.firmar(solicitud, asercion)
        anuncios.consumir(solicitud, "soporte", huella(accion))
        tiempos.append(time.perf_counter() - inicio)
    assert statistics.median(tiempos) < 0.005
