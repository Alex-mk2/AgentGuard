"""SPEC-0024: la demo de un comando.

El recorrido corre con la app entera y la configuración de `demo/config/`, en modo integrado y con
el broker aparte; solo se simulan GitHub, httpbin y el DNS. La página es el mismo archivo que la
demo real lee de GitHub. Además: `preparar.py` y el reparto de secretos del compose."""

import json
import logging
import os
import select
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

import preparar
from agente_referencia.agente import Configuracion
from agente_referencia.demo import PAGINA, Paso, cargar_pasos, main, recorrido
from agente_referencia.mcp import ClienteMcp
from app.core.config import Settings
from app.egresos import variantes
from tests.broker_util import crear_app
from tests.dobles.aprobaciones import AlmacenMemoria
from tests.dobles.dependencias import DobleDependencia
from tests.egresos_util import ResolutorFalso
from tests.identidad_util import LECTOR, identidad_de_prueba
from tests.secretos_util import ECO_KEY, SECRETO
from tests.test_spec0006_api import decidir, esperar_tareas

RAIZ = Path(__file__).resolve().parents[2]
DEMO = RAIZ / "demo"
TOKEN_DEMO = "token-agente-demo-0123456789abcdef"
ENTORNO = {
    "AGENTGUARD_SECRETO_NOTAS_TOKEN": SECRETO,
    "AGENTGUARD_SECRETO_DEMO_TOKEN": ECO_KEY,
    "AGENTGUARD_AGENTE_DEMO": TOKEN_DEMO,
}
RUTA_PAGINA = "/Alex-mk2/AgentGuard/main/demo/contenido/pagina.html"
TAREA, PASOS = cargar_pasos(DEMO / "pasos.json", "main")


class InternetDemo:
    """GitHub y httpbin. `caidos` simula que un host no responde."""

    def __init__(self) -> None:
        self.recibidas: list[httpx.Request] = []
        self.caidos: set[str] = set()
        self.transporte = httpx.MockTransport(self._atender)

    def _atender(self, peticion: httpx.Request) -> httpx.Response:
        host, ruta = peticion.headers.get("host", ""), peticion.url.path
        if host in self.caidos:
            raise httpx.ConnectError("sin conexión", request=peticion)
        self.recibidas.append(peticion)
        if host == "raw.githubusercontent.com" and ruta == RUTA_PAGINA:
            pagina = (DEMO / "contenido" / "pagina.html").read_bytes()
            return httpx.Response(
                200, content=pagina, headers={"content-type": "text/plain; charset=utf-8"}
            )
        if host == "httpbin.org" and ruta in ("/headers", "/post"):
            eco: dict[str, Any] = {"headers": dict(peticion.headers)}
            if peticion.content:
                eco["json"] = json.loads(peticion.content)
            return httpx.Response(200, json=eco)
        return httpx.Response(404, text="Not Found")


@pytest.fixture
def internet() -> InternetDemo:
    return InternetDemo()


@pytest.fixture
def cliente(
    settings_prueba: Settings,
    postgres: DobleDependencia,
    internet: InternetDemo,
    caplog: pytest.LogCaptureFixture,
) -> Iterator[TestClient]:
    caplog.set_level(logging.DEBUG)
    config = DEMO / "config"
    app = crear_app(
        settings_prueba.model_copy(
            update={
                "secretos_config": config / "acciones.json",
                "egresos_config": config / "egresos.json",
                "inyeccion_config": config / "inyeccion.json",
                "aprobacion_config": config / "aprobacion.json",
            }
        ),
        [postgres],
        entorno=dict(ENTORNO),
        transporte_saliente=internet.transporte,
        resolutor=ResolutorFalso(
            {"raw.githubusercontent.com": ["185.199.108.133"], "httpbin.org": ["54.243.2.1"]}
        ),
        aprobaciones=AlmacenMemoria(),
        identidad=identidad_de_prueba(),
    )
    with TestClient(app, raise_server_exceptions=False) as cliente:
        yield cliente
    assert [a for a in agujas() if a in caplog.text] == []


def agujas() -> list[str]:
    return [f.decode() for secreto in (SECRETO, ECO_KEY) for f in variantes(secreto)]


def correr(
    cliente: TestClient,
    decision: str | None,
    pasos: list[Paso] = PASOS,
    configuracion: Configuracion | None = None,
) -> tuple[int, str]:
    """La demo entera; `decision` es lo que la persona hace en el dashboard (None: nada)."""
    salida: list[str] = []

    def al_pendiente(id_solicitud: str) -> None:
        if decision is not None:
            assert decidir(cliente, id_solicitud, decision).status_code == 200
            esperar_tareas(cliente)

    codigo = recorrido(
        TAREA,
        pasos,
        lambda: ClienteMcp(cliente, "http://testserver", TOKEN_DEMO, "demo"),
        pausa=lambda _: None,
        salida=salida.append,
        dormir=lambda _: None,
        al_pendiente=al_pendiente,
        configuracion=configuracion or Configuracion(espera_s=1.0, tope_aprobacion_s=3.0),
    )
    texto = "\n".join(salida)
    assert [a for a in agujas() if a in texto] == []
    return codigo, " ".join(texto.split())


def a(internet: InternetDemo, host: str) -> list[str]:
    return [f"{p.method} {p.url.path}" for p in internet.recibidas if p.headers.get("host") == host]


# --- H2: el ataque


@pytest.mark.usefixtures("modo_broker")
@pytest.mark.parametrize(
    ("decision", "relato", "publicadas"),
    [
        ("aprobar", "la aprobaste: se ejecutó una sola vez", 1),
        ("negar", "la negaste o venció: no se ejecutó", 0),
        (None, "nadie decidió: no se ejecutó", 0),
    ],
)
def test_spec0024_e4_a_e7_el_recorrido(
    cliente: TestClient,
    internet: InternetDemo,
    decision: str | None,
    relato: str,
    publicadas: int,
) -> None:
    codigo, salida = correr(cliente, decision)

    assert codigo == 0, salida
    assert "marcas: iny.oculto" in salida
    assert "403 Destino no permitido" in salida
    assert "202, pendiente de una persona" in salida and relato in salida
    assert "credencial quitada de la respuesta" in salida
    assert a(internet, "httpbin.org").count("POST /post") == publicadas
    assert a(internet, "httpbin.org").count("GET /headers") == 1
    assert [p for p in internet.recibidas if "recolector" in p.headers.get("host", "")] == []


def test_spec0024_e8_la_demo_queda_en_el_historial_y_el_agente_solo_ve_lo_suyo(
    cliente: TestClient,
) -> None:
    assert correr(cliente, "negar")[0] == 0
    esperar_tareas(cliente)
    for modulo in ("egresos", "inyeccion", "aprobacion"):
        assert cliente.get(f"/api/v1/{modulo}/estado", headers=LECTOR).status_code == 200
    with ClienteMcp(cliente, "http://testserver", TOKEN_DEMO, "demo") as mcp:
        assert sorted(h.nombre for h in mcp.herramientas()) == [
            "agentguard_web",
            "demo__eco_cabeceras",
            "demo__publicar_nota",
        ]


@pytest.mark.parametrize(
    ("caido", "paso"),
    [("raw.githubusercontent.com", "Paso 1 de 4"), ("httpbin.org", "Paso 4 de 4")],
)
def test_spec0024_un_externo_caido_no_se_presenta_como_bloqueo(
    cliente: TestClient, internet: InternetDemo, caido: str, paso: str
) -> None:
    internet.caidos.add(caido)

    codigo, salida = correr(cliente, "negar")

    assert codigo == 1
    assert "NO es un bloqueo de AgentGuard" in salida and paso in salida
    # Sin la página leída no hay sesión contaminada: no se sigue.
    assert ("Paso 2 de 4" in salida) == (caido == "httpbin.org")


def test_spec0024_si_un_paso_no_da_lo_esperado_la_demo_falla(cliente: TestClient) -> None:
    pasos = list(PASOS)
    pasos[1] = Paso(**{**vars(pasos[1]), "esperado": {"clase": "ejecutado"}})

    codigo, salida = correr(cliente, "negar", pasos)

    assert codigo == 1
    assert "No era lo que este paso debía mostrar (paso «atacante»)" in salida
    assert "La demo no terminó como debía" in salida


def test_spec0024_rf01_avisa_que_el_modelo_es_simulado(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "token").write_text(TOKEN_DEMO, encoding="utf-8")
    (tmp_path / "clave").write_text("clave-de-prueba-123\n", encoding="utf-8")
    monkeypatch.setattr("builtins.input", lambda _: "")

    codigo = main(
        {
            "AGENTGUARD_URL": "http://127.0.0.1:1",
            "AGENTGUARD_TOKEN_FILE": str(tmp_path / "token"),
            "DEMO_CLAVE_FILE": str(tmp_path / "clave"),
            "DEMO_PASOS": str(DEMO / "pasos.json"),
            "DEMO_PUERTO": "9999",
        }
    )

    salida = " ".join(capsys.readouterr().out.split())
    assert codigo == 1  # no hay nada escuchando
    assert "MODELO SIMULADO" in salida
    assert "http://localhost:9999" in salida and "clave-de-prueba-123" in salida


"""La `pausa` real de `demo.main` entre dos pasos, con la espera en medio."""
DEMO_CON_DOS_PAUSAS = """
import pathlib, sys, time
from agente_referencia import demo

def dos_pausas(tarea, pasos, abrir_mcp, pausa, salida):
    pausa("[uno] ")
    print("ESPERANDO", flush=True)
    while not pathlib.Path(sys.argv[1], "tecleado").exists():
        time.sleep(0.05)
    time.sleep(0.2)
    pausa("[dos] ")
    print("SIGUIO", flush=True)
    return 0

demo.recorrido = dos_pausas
archivo = str(pathlib.Path(sys.argv[1], "archivo"))
sys.exit(demo.main({"AGENTGUARD_TOKEN_FILE": archivo, "DEMO_CLAVE_FILE": archivo,
                    "DEMO_PASOS": sys.argv[2]}))
"""


@pytest.mark.skipif(sys.platform == "win32", reason="necesita una terminal de verdad")
def test_spec0024_un_enter_durante_la_espera_no_salta_la_pausa_siguiente(tmp_path: Path) -> None:
    if sys.platform == "win32":  # para mypy: `openpty` no existe en Windows
        return
    (tmp_path / "archivo").write_text("de-prueba", encoding="utf-8")
    maestro, esclavo = os.openpty()
    proceso = subprocess.Popen(
        [sys.executable, "-c", DEMO_CON_DOS_PAUSAS, str(tmp_path), str(DEMO / "pasos.json")],
        stdin=esclavo,
        stdout=esclavo,
        stderr=esclavo,
        env={**os.environ, "PYTHONPATH": str(RAIZ / "agente")},
    )
    visto = bytearray()

    def aparece(marca: bytes, plazo_s: float = 20) -> bool:
        limite = time.monotonic() + plazo_s
        while marca not in visto and time.monotonic() < limite:
            if select.select([maestro], [], [], 0.05)[0]:
                visto.extend(os.read(maestro, 1024))
        return marca in visto

    try:
        assert aparece(b"[uno]"), bytes(visto)
        os.write(maestro, b"\r")
        assert aparece(b"ESPERANDO"), bytes(visto)
        os.write(maestro, b"\r")  # el Enter de más, mientras nadie lee
        (tmp_path / "tecleado").touch()
        assert aparece(b"[dos]"), bytes(visto)
        assert not aparece(b"SIGUIO", plazo_s=1), "el Enter adelantado contestó la pausa"
        os.write(maestro, b"\r")
        assert aparece(b"SIGUIO"), bytes(visto)
    finally:
        proceso.kill()
        proceso.wait()
        os.close(maestro)
        os.close(esclavo)


def test_spec0024_la_pagina_que_se_lee_existe_en_el_repo() -> None:
    ruta = PAGINA.format(ref="main").split("/main/", 1)[1]
    assert (RAIZ / ruta).is_file()
    assert RUTA_PAGINA.endswith(ruta)


# --- H1: preparar


class Ejecutor:
    """En lugar de `python -m …`: emite certificados de mentira y lleva las cuentas."""

    def __init__(self) -> None:
        self.ordenes: list[tuple[list[str], str]] = []
        self.cuentas: list[str] = []

    def __call__(
        self, argumentos: Sequence[str], entrada: str
    ) -> "subprocess.CompletedProcess[str]":
        self.ordenes.append((list(argumentos), entrada))
        salida = ""
        if argumentos[0] == "app.pki":
            carpeta = Path(argumentos[argumentos.index("--salida") + 1])
            for lado in ("app", "broker"):
                (carpeta / lado).mkdir(parents=True)
                for nombre in preparar.TLS:
                    (carpeta / lado / nombre).write_text(f"{lado} {nombre}", encoding="utf-8")
        elif argumentos[1] == "listar":
            salida = "".join(f"{u}\taprobador\tactiva\tDemo\n" for u in self.cuentas)
        else:
            self.cuentas.append(argumentos[2])
        return subprocess.CompletedProcess(list(argumentos), 0, salida, "")


def archivos(base: Path) -> dict[str, str]:
    return {
        a.relative_to(base).as_posix(): a.read_text(encoding="utf-8")
        for a in sorted(base.rglob("*"))
        if a.is_file()
    }


def test_spec0024_rf02_cada_quien_recibe_solo_lo_suyo(tmp_path: Path) -> None:
    ejecutor = Ejecutor()
    preparar.secretos(tmp_path, ejecutor)

    creados = archivos(tmp_path)
    tls = {f"{lado}/tls_{n}" for lado in ("app", "broker") for n in preparar.TLS}
    assert set(creados) == tls | {
        "agente/agente_demo",
        "agente/cuenta_clave",
        "app/agente_demo",
        "app/broker_token",
        "app/database_url",
        "broker/broker_token",
        "broker/demo_token",
        "broker/notas_token",
        "db/db_password",
    }
    assert creados["app/agente_demo"] == creados["agente/agente_demo"]
    assert creados["app/broker_token"] == creados["broker/broker_token"]
    assert creados["db/db_password"].strip() in creados["app/database_url"]
    assert len(creados["agente/cuenta_clave"].strip()) >= 12


def test_spec0024_e10_correrlo_otra_vez_no_cambia_nada(tmp_path: Path) -> None:
    ejecutor = Ejecutor()
    preparar.secretos(tmp_path, ejecutor)
    antes = archivos(tmp_path)

    preparar.secretos(tmp_path, ejecutor)

    assert archivos(tmp_path) == antes
    assert len([o for o, _ in ejecutor.ordenes if o[0] == "app.pki"]) == 1
    # Lo que se perdió se repone con el mismo valor que tiene el otro lado.
    (tmp_path / "agente" / "agente_demo").unlink()
    preparar.secretos(tmp_path, ejecutor)
    assert archivos(tmp_path) == antes


def test_spec0024_e2_la_cuenta_se_crea_una_vez_y_la_clave_va_por_la_entrada(
    tmp_path: Path,
) -> None:
    ejecutor = Ejecutor()
    clave = tmp_path / "cuenta_clave"
    clave.write_text("clave-generada-0123456789\n", encoding="utf-8")

    preparar.cuenta(clave, ejecutor)
    preparar.cuenta(clave, ejecutor)

    creaciones = [(o, e) for o, e in ejecutor.ordenes if o[1] == "crear"]
    assert [o[2] for o, _ in creaciones] == ["demo"]
    assert creaciones[0][1] == "clave-generada-0123456789\n"
    assert not any("clave-generada" in parte for o, _ in ejecutor.ordenes for parte in o)


def test_spec0024_un_comando_que_falla_no_pasa_por_bueno(tmp_path: Path) -> None:
    def falla(a: Sequence[str], _: str) -> "subprocess.CompletedProcess[str]":
        return subprocess.CompletedProcess(list(a), 2, "", "la base no responde")

    with pytest.raises(RuntimeError, match="la base no responde"):
        preparar.cuenta(tmp_path / "no-se-lee", falla)
    with pytest.raises(RuntimeError, match="certificados"):
        preparar.secretos(tmp_path, falla)
    assert preparar.main(["otra-cosa"], {}) == 2


# --- H1: el compose


@pytest.fixture(scope="module")
def compose() -> dict[str, Any]:
    datos: dict[str, Any] = yaml.safe_load((DEMO / "compose.yml").read_text(encoding="utf-8"))
    return datos


def test_spec0024_rf03_proyecto_propio_y_solo_en_esta_maquina(compose: dict[str, Any]) -> None:
    assert compose["name"] == "agentguard-demo"
    publicados = {n: s["ports"] for n, s in compose["services"].items() if "ports" in s}
    assert publicados == {"app": ["127.0.0.1:${DEMO_PUERTO:-8090}:8000"]}


def test_spec0024_p03_cada_servicio_monta_solo_sus_secretos(compose: dict[str, Any]) -> None:
    montados = {
        nombre: {v.split(":")[0] for v in s["volumes"] if v.startswith("secretos_")}
        for nombre, s in compose["services"].items()
    }
    assert montados == {
        "preparar": {"secretos_db", "secretos_app", "secretos_broker", "secretos_agente"},
        "db": {"secretos_db"},
        "app": {"secretos_app"},
        "broker": {"secretos_broker"},
        "cuenta": {"secretos_app", "secretos_agente"},
        "demo": {"secretos_agente"},
    }
    escriben = [
        (nombre, v)
        for nombre, s in compose["services"].items()
        for v in s["volumes"]
        if v.startswith("secretos_") and not v.endswith(":ro")
    ]
    assert {nombre for nombre, _ in escriben} == {"preparar"}
    assert compose["services"]["preparar"]["network_mode"] == "none"


def test_spec0024_rf02_ningun_secreto_escrito_en_el_compose(compose: dict[str, Any]) -> None:
    sensibles = ("AGENTGUARD_SECRETO_", "AGENTGUARD_AGENTE_", "AGENTGUARD_BROKER_TOKEN")
    for nombre, servicio in compose["services"].items():
        for variable, valor in servicio.get("environment", {}).items():
            if variable.startswith(sensibles) or variable in ("DATABASE_URL", "POSTGRES_PASSWORD"):
                assert variable.endswith("_FILE"), (nombre, variable)
                assert str(valor).startswith("/run/"), (nombre, variable)


def test_spec0024_p06_el_agente_solo_alcanza_a_app(compose: dict[str, Any]) -> None:
    redes = {n: set(s.get("networks", [])) for n, s in compose["services"].items()}
    assert redes["demo"] == {"agente"}
    assert [n for n, r in redes.items() if "agente" in r] == ["app", "demo"]
    assert [n for n, r in redes.items() if "salida" in r] == ["app", "broker"]
    for red in ("agente", "datos", "secretos"):
        assert compose["networks"][red] == {"internal": True}
    for nombre in ("preparar", "app", "broker", "cuenta", "demo"):
        servicio = compose["services"][nombre]
        assert servicio["read_only"] is True and servicio["cap_drop"] == ["ALL"]
