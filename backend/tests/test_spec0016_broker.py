"""SPEC-0016, el broker servido de verdad (`python -m app.broker`) en 127.0.0.1: canal con TLS
mutuo, token encima, salud solo local, rotación sin perder anuncios ni firmas y apagado limpio.

Sin red hacia afuera: sin `EGRESOS_CONFIG` no sale ninguna petición, así que una acción llega hasta
la salida y ahí se bloquea."""

import json
import os
import signal
import socket
import ssl
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.broker import ConfigBroker, crear_app_broker
from tests.broker_util import TOKEN_SERVICIO
from tests.firma_util import Autenticador, escribir_configuracion
from tests.secretos_util import ECO_KEY, SECRETO, escribir
from tests.test_spec0015_broker import _config
from tests.tls_util import arbol, crudo, rotativo

BACKEND = Path(__file__).resolve().parents[1]
CON_TOKEN = {"Authorization": f"Bearer {TOKEN_SERVICIO}"}
ACCION = "github.borrar_repo"
VALORES = {"owner": "acme", "repo": "web"}
SOLICITUD = "solicitud-de-prueba-0123456789"


def _libres(cuantos: int) -> list[int]:
    abiertos = [socket.socket() for _ in range(cuantos)]
    for abierto in abiertos:
        abierto.bind(("127.0.0.1", 0))
    puertos = [abierto.getsockname()[1] for abierto in abiertos]
    for abierto in abiertos:
        abierto.close()
    return puertos


@dataclass
class Broker:
    proceso: subprocess.Popen[bytes]
    canal: int
    pagina: int
    salud: int
    certs: Path
    log: Path
    alex: Autenticador
    origen: str

    def pedir(
        self,
        metodo: str,
        ruta: str,
        contexto: ssl.SSLContext | None = None,
        **opciones: Any,
    ) -> httpx.Response:
        """Por el canal, con el certificado de `app` salvo que se pase otro contexto."""
        contexto = contexto or rotativo("cliente", self.certs / "app").contexto
        with httpx.Client(verify=_simple(contexto), trust_env=False, timeout=10) as cliente:
            return cliente.request(metodo, f"https://localhost:{self.canal}{ruta}", **opciones)


def _simple(contexto: ssl.SSLContext) -> ssl.SSLContext:
    """El cliente síncrono usa `wrap_socket`, no `wrap_bio`: se le da el contexto vigente."""
    rotador = getattr(contexto, "rotativo", None)
    return contexto if rotador is None else rotador.actual()


@contextmanager
def broker_de_verdad(
    tmp_path: Path, *, tls: bool = True, pagina_tls: bool = False, rotar_ya: bool = False
) -> Iterator[Broker]:
    certs = arbol(tmp_path / "certs")
    canal, pagina, salud = _libres(3)
    alex = Autenticador(-7, usuario="alex")
    origen = f"{'https' if pagina_tls else 'http'}://localhost:{pagina}"
    entorno = {
        "PATH": os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "PYTHONPATH": str(BACKEND),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PORT": str(canal),
        "FIRMA_PUERTO": str(pagina),
        "SALUD_PUERTO": str(salud),
        "SECRETOS_CONFIG": str(escribir(tmp_path, _config())),
        "APROBADORES_CONFIG": str(escribir_configuracion(tmp_path, alex, origenes=(origen,))),
        "AGENTGUARD_BROKER_TOKEN": TOKEN_SERVICIO,
        "AGENTGUARD_SECRETO_GITHUB_TOKEN": SECRETO,
        "AGENTGUARD_SECRETO_ECO_KEY": ECO_KEY,
    }
    if tls:
        entorno["BROKER_TLS_CERT"] = str(certs / "broker" / "cert.pem")
        entorno["BROKER_TLS_CLAVE"] = str(certs / "broker" / "clave.pem")
        entorno["BROKER_TLS_CA_CLIENTES"] = str(certs / "broker" / "ca.pem")
    if pagina_tls:
        entorno["FIRMA_TLS_CERT"] = str(certs / "broker" / "cert.pem")
        entorno["FIRMA_TLS_CLAVE"] = str(certs / "broker" / "clave.pem")
    if rotar_ya:
        # Revisar los certificados en cada conexión, para no esperar 30 s en la prueba. Va por
        # `sitecustomize` porque el arranque se vuelve a ejecutar a sí mismo (memfd).
        (tmp_path / "rapido").mkdir()
        (tmp_path / "rapido" / "sitecustomize.py").write_text(
            "import app.pki.contexto\napp.pki.contexto.CADA_S = 0.0\n"
        )
        entorno["PYTHONPATH"] = f"{tmp_path / 'rapido'}{os.pathsep}{BACKEND}"
    log = tmp_path / "broker.log"
    with log.open("wb") as salida:
        proceso = subprocess.Popen(
            [sys.executable, "-m", "app.broker"],
            cwd=tmp_path,
            env=entorno,
            stdout=salida,
            stderr=subprocess.STDOUT,
        )
    broker = Broker(proceso, canal, pagina, salud, certs, log, alex, origen)
    try:
        _esperar(broker, salud if tls else canal)
        yield broker
    finally:
        if proceso.poll() is None:
            proceso.kill()
        proceso.wait(10)


def _esperar(broker: Broker, puerto: int) -> None:
    limite = time.monotonic() + 30
    while time.monotonic() < limite:
        if broker.proceso.poll() is not None:
            break
        try:
            url = f"http://127.0.0.1:{puerto}/api/v1/health"
            if httpx.get(url, trust_env=False, timeout=1).status_code == 200:
                _esperar_pagina(broker)
                return
        except httpx.HTTPError:
            time.sleep(0.1)
    pytest.fail("El broker no arrancó:\n" + broker.log.read_text(errors="replace"))


def _esperar_pagina(broker: Broker) -> None:
    for _ in range(100):
        with socket.socket() as prueba:
            if prueba.connect_ex(("127.0.0.1", broker.pagina)) == 0:
                return
        time.sleep(0.1)
    pytest.fail("La página no abrió su puerto")


def _firmar(broker: Broker, pagina: ssl.SSLContext | bool) -> None:
    vence = (datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=20)).isoformat()
    anuncio = broker.pedir(
        "POST",
        f"/interno/v1/anuncios/{ACCION}",
        json={"solicitud": SOLICITUD, "agente": "soporte", "parametros": VALORES, "vence": vence},
        headers=CON_TOKEN,
    )
    assert anuncio.status_code == 201, anuncio.text
    with httpx.Client(verify=pagina, trust_env=False, base_url=broker.origen) as cliente:
        desafio = cliente.get(f"/pagina/v1/solicitudes/{SOLICITUD}").json()["desafio"]
        asercion = broker.alex.firmar_en(desafio, origen=broker.origen)
        firmada = cliente.post(
            f"/pagina/v1/solicitudes/{SOLICITUD}/firma",
            json=asercion.model_dump(),
            headers={"Origin": broker.origen},
        )
    assert firmada.status_code == 200, firmada.text


def _ejecutar(broker: Broker) -> dict[str, Any]:
    cuerpo = {"agente": "soporte", "parametros": VALORES, "solicitud": SOLICITUD}
    ruta = f"/interno/v1/acciones/{ACCION}"
    resultado: dict[str, Any] = broker.pedir("POST", ruta, json=cuerpo, headers=CON_TOKEN).json()
    return resultado


def _vigencia(broker: Broker) -> str:
    contexto = ssl.create_default_context(cafile=broker.certs / "app" / "ca.pem")
    contexto.load_cert_chain(broker.certs / "app" / "cert.pem", broker.certs / "app" / "clave.pem")
    with socket.create_connection(("127.0.0.1", broker.canal), timeout=5) as crudo_:
        with contexto.wrap_socket(crudo_, server_hostname="localhost") as seguro:
            certificado = seguro.getpeercert()
    assert certificado is not None
    return str(certificado["notAfter"])


def test_spec0016_rf03_tls_mutuo_y_ademas_el_token(tmp_path: Path) -> None:
    with broker_de_verdad(tmp_path) as broker:
        assert broker.pedir("GET", "/interno/v1/estado", headers=CON_TOKEN).status_code == 200
        assert broker.pedir("GET", "/interno/v1/estado").status_code == 401
        # CE-2: con el token y sin certificado de cliente no hay respuesta HTTP.
        with pytest.raises(httpx.HTTPError):
            broker.pedir(
                "GET",
                "/interno/v1/estado",
                contexto=crudo(broker.certs / "app" / "ca.pem"),
                headers=CON_TOKEN,
            )
        # RF-01: tampoco en claro.
        with pytest.raises(httpx.HTTPError):
            httpx.get(
                f"http://127.0.0.1:{broker.canal}/interno/v1/estado",
                headers=CON_TOKEN,
                trust_env=False,
                timeout=5,
            )


def test_spec0016_p05_la_salud_solo_responde_la_salud_y_solo_local(tmp_path: Path) -> None:
    with broker_de_verdad(tmp_path) as broker:
        base = f"http://127.0.0.1:{broker.salud}"
        assert httpx.get(f"{base}/api/v1/health", trust_env=False).json() == {"estado": "ok"}
        for ruta in ("/interno/v1/estado", "/firmar", "/pagina/v1/solicitudes/x"):
            respuesta = httpx.get(base + ruta, headers=CON_TOKEN, trust_env=False)
            assert respuesta.status_code == 404
        propia = socket.gethostbyname(socket.gethostname())
        if not propia.startswith("127."):
            with socket.socket() as prueba:
                prueba.settimeout(3)
                assert prueba.connect_ex((propia, broker.salud)) != 0


def test_spec0016_ce3_rotar_no_pierde_anuncios_ni_firmas(tmp_path: Path) -> None:
    with broker_de_verdad(tmp_path, rotar_ya=True) as broker:
        _firmar(broker, True)
        antes = _vigencia(broker)
        arbol(broker.certs, dias=30)
        assert _vigencia(broker) != antes
        # La firma hecha antes de rotar sigue valiendo, una vez: llega hasta la salida.
        assert _ejecutar(broker)["codigo"] == "bloqueado"
        assert _ejecutar(broker)["motivo"] == "usada"


def test_spec0016_d03_la_pagina_con_https(tmp_path: Path) -> None:
    with broker_de_verdad(tmp_path, pagina_tls=True) as broker:
        navegador = crudo(broker.certs / "ca" / "ca.pem")
        _firmar(broker, navegador)  # sin certificado de cliente
        assert _ejecutar(broker)["codigo"] == "bloqueado"
        with pytest.raises(httpx.HTTPError):
            httpx.get(f"http://127.0.0.1:{broker.pagina}/firmar", trust_env=False, timeout=5)


def test_spec0016_sin_tls_todo_sigue_como_antes(tmp_path: Path) -> None:
    with broker_de_verdad(tmp_path, tls=False) as broker:
        base = f"http://127.0.0.1:{broker.canal}"
        assert httpx.get(f"{base}/interno/v1/estado", trust_env=False).status_code == 401
        with socket.socket() as prueba:
            assert prueba.connect_ex(("127.0.0.1", broker.salud)) != 0  # sin tercer socket


@pytest.mark.skipif(sys.platform == "win32", reason="Windows no entrega SIGTERM")
@pytest.mark.parametrize(("tls", "pagina_tls"), [(False, False), (True, False), (True, True)])
def test_spec0016_p04_sigterm_apaga_todos_los_servidores(
    tmp_path: Path, tls: bool, pagina_tls: bool
) -> None:
    with broker_de_verdad(tmp_path, tls=tls, pagina_tls=pagina_tls) as broker:
        broker.proceso.send_signal(signal.SIGTERM)
        assert broker.proceso.wait(15) in (0, -signal.SIGTERM)
        log = broker.log.read_text(errors="replace")
    assert "Application shutdown complete" in log and "Traceback" not in log
    assert SECRETO not in log and TOKEN_SERVICIO not in log


@pytest.mark.parametrize(
    ("ajustes", "motivo"),
    [
        ({"broker_tls_cert": "x"}, "falta BROKER_TLS_CLAVE, BROKER_TLS_CA_CLIENTES"),
        ({"broker_tls_ca_clientes": "x"}, "falta BROKER_TLS_CERT, BROKER_TLS_CLAVE"),
        ({"firma_tls_cert": "x"}, "falta FIRMA_TLS_CLAVE"),
        (
            {
                "broker_tls_cert": "/no/existe",
                "broker_tls_clave": "/no/existe",
                "broker_tls_ca_clientes": "/no/existe",
            },
            "BROKER_TLS_CERT: no se pudo leer",
        ),
    ],
)
def test_spec0016_p06_tls_a_medias_no_arranca(ajustes: dict[str, str], motivo: str) -> None:
    config = ConfigBroker(**ajustes)  # type: ignore[arg-type]
    with pytest.raises(SystemExit) as salida:
        crear_app_broker(config, {"AGENTGUARD_BROKER_TOKEN": TOKEN_SERVICIO})
    assert motivo in str(salida.value) and "/no/existe" not in str(salida.value)


def test_spec0016_p05_puerto_de_salud_repetido(tmp_path: Path) -> None:
    certs = arbol(tmp_path)
    config = ConfigBroker(
        broker_tls_cert=str(certs / "broker" / "cert.pem"),
        broker_tls_clave=str(certs / "broker" / "clave.pem"),
        broker_tls_ca_clientes=str(certs / "broker" / "ca.pem"),
        salud_puerto=8001,
    )
    with pytest.raises(SystemExit, match="SALUD_PUERTO"):
        crear_app_broker(config, {"AGENTGUARD_BROKER_TOKEN": TOKEN_SERVICIO})


def test_spec0016_p05_el_healthcheck_de_la_imagen_sabe_cual_usar() -> None:
    imagen = (BACKEND.parent / "Dockerfile").read_text(encoding="utf-8")
    lineas = (linea.strip() for linea in imagen.splitlines())
    linea = next(x for x in lineas if x.startswith('CMD ["python", "-c"'))
    guion = json.loads(linea.removeprefix("CMD "))[2]
    assert "BROKER_TLS_CERT" in guion and "8003" in guion
    compile(guion, "healthcheck", "exec")
