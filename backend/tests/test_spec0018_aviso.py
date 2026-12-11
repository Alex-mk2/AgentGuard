"""SPEC-0018: el aviso de una solicitud trae un enlace a ella (sin red ni base)."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.aprobacion import Motivo, Pendiente, Puerta
from app.aprobacion.config import (
    ConfiguracionAprobacion,
    ConfiguracionAprobacionInvalida,
    cargar_configuracion,
)
from app.aprobacion.modelos import Solicitud
from app.core.config import Settings
from app.inyeccion import Sesion
from app.main import crear_app
from tests.dobles.aprobaciones import AlmacenMemoria
from tests.dobles.dependencias import DobleDependencia
from tests.identidad_util import identidad_de_prueba
from tests.secretos_util import ApiFalsa
from tests.test_spec0006_api import (
    ISSUE,
    PARAMETROS_ISSUE,
    armar,
    contaminada,
    esperar_tareas,
)


class Reloj:
    def __init__(self) -> None:
        self.ahora = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.ahora

    def avanzar(self, minutos: float) -> None:
        self.ahora += timedelta(minutes=minutos)


# --- RF-01: `url_dashboard`


@pytest.mark.parametrize(
    ("escrita", "guardada"),
    [
        ("https://agentguard.ejemplo.com", "https://agentguard.ejemplo.com"),
        ("https://agentguard.ejemplo.com/", "https://agentguard.ejemplo.com"),
        ("https://agentguard.ejemplo.com:8443/panel/", "https://agentguard.ejemplo.com:8443/panel"),
        ("http://localhost:8000", "http://localhost:8000"),
        ("http://127.0.0.1:8000", "http://127.0.0.1:8000"),
        ("http://192.168.1.5", "http://192.168.1.5"),
        ("http://[::1]:8000", "http://[::1]:8000"),
        ("http://dashboard", "http://dashboard"),
        ("http://agentguard:8000", "http://agentguard:8000"),
    ],
)
def test_spec0018_rf01_url_dashboard_valida(escrita: str, guardada: str) -> None:
    config = ConfiguracionAprobacion(url_dashboard=escrita)
    assert config.url_dashboard == guardada


def test_spec0018_rf01_sin_url_dashboard_no_hay_enlace() -> None:
    assert ConfiguracionAprobacion().url_dashboard is None
    assert ConfiguracionAprobacion(url_dashboard=None).url_dashboard is None


@pytest.mark.parametrize(
    "escrita",
    [
        "http://agentguard.ejemplo.com",  # http hacia un dominio
        "http://8.8.8.8",  # http hacia una IP pública
        "ftp://agentguard.ejemplo.com",
        "agentguard.ejemplo.com",  # sin esquema
        "https://",  # sin host
        "https://usuario:clave@agentguard.ejemplo.com",
        "https://usuario@agentguard.ejemplo.com",
        "https://agentguard.ejemplo.com?x=1",
        "https://agentguard.ejemplo.com/?",
        "https://agentguard.ejemplo.com#frag",
        "https://agentguard.ejemplo.com/#",
        "https://agentguard.ejemplo.com:no",  # puerto que no es número
        "https://agentguard .ejemplo.com",  # espacio
        "https://agentguard.ejemplo.com/\npanel",  # salto de línea
        "https://agentguard.ejemplo.com/ñ",  # no ASCII
        "https://agentguard.ejemplo.com/" + "a" * 200,  # largo de más
        "",
    ],
)
def test_spec0018_rf01_url_dashboard_invalida(escrita: str) -> None:
    with pytest.raises(ValueError, match="url_dashboard"):
        ConfiguracionAprobacion(url_dashboard=escrita)


def test_spec0018_rf01_el_limite_de_largo_es_200() -> None:
    base = "https://a.ejemplo.com/"
    assert ConfiguracionAprobacion(url_dashboard=base + "a" * (200 - len(base))).url_dashboard
    with pytest.raises(ValueError, match="url_dashboard"):
        ConfiguracionAprobacion(url_dashboard=base + "a" * (201 - len(base)))


def test_spec0018_rf01_una_url_invalida_deja_la_configuracion_invalida(tmp_path: Path) -> None:
    ruta = tmp_path / "aprobacion.json"
    secreto = "valor-que-no-se-refleja"
    ruta.write_text(
        json.dumps({"url_dashboard": f"http://{secreto}.ejemplo.com"}), encoding="utf-8"
    )
    with pytest.raises(ConfiguracionAprobacionInvalida) as error:
        cargar_configuracion(ruta)
    assert "url_dashboard" in str(error.value)
    assert secreto not in str(error.value)

    ruta.write_text(json.dumps({"url_dashboard": "https://agentguard.ejemplo.com/"}), "utf-8")
    assert cargar_configuracion(ruta).url_dashboard == "https://agentguard.ejemplo.com"


# --- E1, E6, RF-02: el enlace en el aviso

AVISO_DE_HOY = (
    "AgentGuard: el agente «{agente}» pide POST web (sesión contaminada por web). "
    "Solicitud {prefijo}…: apruébala o niégala en /modulos/aprobacion."
)


@pytest.fixture
def reloj() -> Reloj:
    return Reloj()


@pytest.fixture
def almacen() -> AlmacenMemoria:
    return AlmacenMemoria()


async def avisos_de(
    config: ConfiguracionAprobacion, almacen: AlmacenMemoria, reloj: Reloj
) -> tuple[Solicitud, list[str]]:
    puerta = Puerta(almacen, config, reloj=reloj)
    enviados: list[str] = []

    async def notificador(accion: str, texto: str) -> None:
        enviados.append(texto)

    puerta.notificador = notificador
    with pytest.raises(Pendiente) as error:
        await puerta.exigir(
            "soporte",
            Sesion("a" * 32, "soporte", False, None, None),
            "web",
            "POST",
            {"accion": "web", "metodo": "POST", "valores": {"titulo": "dato-privado"}},
            {"titulo": "dato-privado"},
            Motivo("sesion_contaminada", "web"),
            None,
        )
    await puerta.esperar_tareas()
    return error.value.solicitud, enviados


async def test_spec0018_e1_el_aviso_termina_en_el_enlace_con_el_prefijo(
    almacen: AlmacenMemoria, reloj: Reloj
) -> None:
    config = ConfiguracionAprobacion(notificar="avisos.x", url_dashboard="https://ag.ejemplo.com/")
    solicitud, enviados = await avisos_de(config, almacen, reloj)
    prefijo = solicitud.id[:8]
    assert len(enviados) == 1
    esperado = AVISO_DE_HOY.format(agente="soporte", prefijo=prefijo)
    assert enviados[0] == (
        f"{esperado} Ábrela: https://ag.ejemplo.com/modulos/aprobacion?solicitud={prefijo}"
    )


async def test_spec0018_e6_el_enlace_no_lleva_el_id_completo_ni_parametros(
    almacen: AlmacenMemoria, reloj: Reloj
) -> None:
    config = ConfiguracionAprobacion(notificar="avisos.x", url_dashboard="https://ag.ejemplo.com")
    solicitud, enviados = await avisos_de(config, almacen, reloj)
    texto = enviados[0]
    assert solicitud.id not in texto and solicitud.id[:9] not in texto
    assert "dato-privado" not in texto
    enlace = texto.rsplit(" ", 1)[1]
    assert enlace.count("?") == 1 and enlace.count("&") == 0 and "#" not in enlace


async def test_spec0018_e1_sin_url_dashboard_el_aviso_es_el_de_hoy(
    almacen: AlmacenMemoria, reloj: Reloj
) -> None:
    config = ConfiguracionAprobacion(notificar="avisos.x")
    solicitud, enviados = await avisos_de(config, almacen, reloj)
    assert enviados == [AVISO_DE_HOY.format(agente="soporte", prefijo=solicitud.id[:8])]


async def test_spec0018_rf02_un_prefijo_que_no_cumple_el_patron_sale_sin_enlace(
    almacen: AlmacenMemoria, reloj: Reloj
) -> None:
    config = ConfiguracionAprobacion(notificar="avisos.x", url_dashboard="https://ag.ejemplo.com")
    puerta = Puerta(almacen, config, reloj=reloj)
    anomala = Solicitud(
        id="ab cd?ef#gh-resto",
        agente="soporte",
        sesion=b"s",
        sesion_corta="aaaa",
        destino="web",
        metodo="POST",
        huella=b"h",
        motivo="sesion_contaminada",
        origen="web",
        estado="pendiente",
        creada=reloj(),
        vence=reloj(),
        senales={},
        parametros={},
    )
    assert puerta._enlace(anomala) is None


# --- RF-05: `/estado`


@pytest.mark.parametrize(("url", "activo"), [("https://ag.ejemplo.com/panel", True), (None, False)])
async def test_spec0018_rf05_el_estado_dice_si_hay_enlace_pero_no_la_direccion(
    almacen: AlmacenMemoria, reloj: Reloj, url: str | None, activo: bool
) -> None:
    puerta = Puerta(almacen, ConfiguracionAprobacion(url_dashboard=url), reloj=reloj)
    estado = await puerta.estado()
    assert estado["enlace_aviso"] is activo
    assert "ag.ejemplo.com" not in json.dumps(estado)


# --- API de punta a punta y la ruta con query


@pytest.mark.usefixtures("modo_broker")
def test_spec0018_e1_un_202_real_avisa_con_el_enlace_de_esa_solicitud(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path
) -> None:
    api = ApiFalsa()
    with armar(
        settings_prueba,
        postgres,
        tmp_path,
        api,
        aprobacion={"notificar": "aviso.enviar", "url_dashboard": "https://ag.ejemplo.com"},
        almacen=AlmacenMemoria(),
    ) as cliente:
        sesion = contaminada(cliente, api)
        respuesta = cliente.post(ISSUE, json=PARAMETROS_ISSUE, headers=sesion)
        assert respuesta.status_code == 202
        id_solicitud = respuesta.json()["aprobacion"]["id"]
        esperar_tareas(cliente)
        avisos = [p for p in api.recibidas if p.url.path == "/aviso"]
        assert len(avisos) == 1
        texto = json.loads(avisos[0].content)["texto"]
        assert texto.endswith(
            f" Ábrela: https://ag.ejemplo.com/modulos/aprobacion?solicitud={id_solicitud[:8]}"
        )
        assert id_solicitud not in texto


@pytest.fixture
def cliente_web(
    settings_prueba: Settings, postgres: DobleDependencia, tmp_path: Path
) -> Iterator[TestClient]:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>AgentGuard</title>", encoding="utf-8")
    settings = settings_prueba.model_copy(update={"frontend_dist": dist})
    with TestClient(
        crear_app(settings, [postgres], identidad=identidad_de_prueba()),
        raise_server_exceptions=False,
    ) as cliente:
        yield cliente


def test_spec0018_e6_el_enlace_carga_la_misma_pagina_de_siempre(cliente_web: TestClient) -> None:
    """Una vista previa del enlace (un GET) recibe el `index.html` de toda ruta: sin datos."""
    sin_query = cliente_web.get("/modulos/aprobacion")
    con_query = cliente_web.get("/modulos/aprobacion?solicitud=ab12CD34")
    assert con_query.status_code == 200 and con_query.text == sin_query.text
    assert "ab12CD34" not in con_query.text
