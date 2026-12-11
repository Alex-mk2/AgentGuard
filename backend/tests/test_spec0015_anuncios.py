"""SPEC-0015, `app/firma`: anuncios, firmas en la página, consumo al ejecutar y registro (E1,
E3 a E5, E8, E9, P-03 a P-05, P-08, P-09, RF-03, RF-06). Sin navegador:
`tests/firma_util.Autenticador`."""

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.firma import (
    MAX_VIGENCIA,
    TOLERANCIA,
    AnuncioRechazado,
    Anuncios,
    ConfiguracionAprobadoresInvalida,
    FirmaInvalida,
    PedidoRegistro,
    Registro,
    RegistroRechazado,
    Verificador,
    b64url,
    cargar,
    huella,
)
from app.firma.anuncios import RETENCION
from tests.firma_util import (
    ORIGEN,
    ORIGEN_PAGINA,
    UP,
    UV,
    Autenticador,
    configuracion,
    escribir_configuracion,
)

AHORA = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
VENCE = AHORA + timedelta(minutes=20)
SOLICITUD = "s" * 32
ACCION, METODO = "github.borrar_repo", "DELETE"
VALORES = {"owner": "acme", "repo": "produccion"}
HUELLA = huella({"accion": ACCION, "metodo": METODO, "valores": VALORES})


class Reloj:
    def __init__(self) -> None:
        self.ahora = AHORA

    def __call__(self) -> datetime:
        return self.ahora


@pytest.fixture(scope="module")
def alex() -> Autenticador:
    return Autenticador(-7, usuario="alex")


@pytest.fixture(scope="module")
def ana() -> Autenticador:
    return Autenticador(-8, usuario="ana")


@pytest.fixture
def reloj() -> Reloj:
    return Reloj()


@pytest.fixture
def anuncios(tmp_path: Path, alex: Autenticador, ana: Autenticador, reloj: Reloj) -> Anuncios:
    ruta = escribir_configuracion(tmp_path, alex, ana, origenes=(ORIGEN_PAGINA,))
    return Anuncios(Verificador(cargar(ruta), reloj=reloj), reloj=reloj)


def _anunciar(anuncios: Anuncios, solicitud: str = SOLICITUD, **cambios: Any) -> bool:
    datos: dict[str, Any] = {
        "solicitud": solicitud,
        "agente": "soporte",
        "accion": ACCION,
        "metodo": METODO,
        "valores": VALORES,
        "vence": VENCE,
        "host": "api.github.com",
        "descripcion": "Borra un repositorio",
        **cambios,
    }
    return anuncios.anunciar(**datos)


def _firmar(anuncios: Anuncios, autenticador: Autenticador, **alterar: Any) -> str:
    desafio = anuncios.vista(SOLICITUD).desafio
    return anuncios.firmar(SOLICITUD, autenticador.firmar_en(desafio, **alterar))


def _motivo(funcion: Any, *argumentos: Any) -> str:
    with pytest.raises(FirmaInvalida) as error:
        funcion(*argumentos)
    return error.value.motivo


# --- anunciar (E1, P-03)


def test_spec0015_anunciar_y_ver(anuncios: Anuncios) -> None:
    assert _anunciar(anuncios) is True
    vista = anuncios.vista(SOLICITUD)
    assert (vista.agente, vista.accion, vista.metodo, vista.host) == (
        "soporte",
        ACCION,
        METODO,
        "api.github.com",
    )
    assert vista.parametros == VALORES and vista.firmante is None
    assert vista.rp_id == "localhost" and len(vista.credenciales) == 2
    assert vista.vence == VENCE


def test_spec0015_el_mismo_anuncio_dos_veces(anuncios: Anuncios) -> None:
    assert _anunciar(anuncios) is True
    assert _anunciar(anuncios) is False


@pytest.mark.parametrize(
    "cambio",
    [
        {"valores": {"owner": "acme", "repo": "web"}},
        {"accion": "github.crear_issue"},
        {"agente": "otro"},
        {"vence": VENCE + timedelta(minutes=1)},
    ],
)
def test_spec0015_mismo_id_otros_datos(anuncios: Anuncios, cambio: dict[str, Any]) -> None:
    """Se conserva el primero: un principal no puede cambiar lo que ya se muestra."""
    _anunciar(anuncios)
    with pytest.raises(AnuncioRechazado) as error:
        _anunciar(anuncios, **cambio)
    assert error.value.motivo == "distinto"
    assert anuncios.vista(SOLICITUD).parametros == VALORES


def test_spec0015_topes(tmp_path: Path, alex: Autenticador, reloj: Reloj) -> None:
    ruta = escribir_configuracion(tmp_path, alex, origenes=(ORIGEN_PAGINA,))
    anuncios = Anuncios(Verificador(cargar(ruta)), reloj=reloj, max_total=3, max_por_agente=2)
    _anunciar(anuncios, "a" * 32)
    _anunciar(anuncios, "b" * 32)
    with pytest.raises(AnuncioRechazado) as por_agente:
        _anunciar(anuncios, "c" * 32)
    _anunciar(anuncios, "c" * 32, agente="otro")
    with pytest.raises(AnuncioRechazado) as total:
        _anunciar(anuncios, "d" * 32, agente="tercero")
    assert por_agente.value.motivo == total.value.motivo == "tope"


def test_spec0015_vencimiento_acotado(anuncios: Anuncios) -> None:
    _anunciar(anuncios, vence=AHORA + timedelta(days=30))
    assert anuncios.vista(SOLICITUD).vence == AHORA + MAX_VIGENCIA


def test_spec0015_anuncio_ya_vencido(anuncios: Anuncios) -> None:
    with pytest.raises(AnuncioRechazado) as error:
        _anunciar(anuncios, vence=AHORA - TOLERANCIA - timedelta(seconds=1))
    assert error.value.motivo == "vencido"


def test_spec0015_sin_configuracion_no_anuncia(alex: Autenticador) -> None:
    for verificador in (Verificador(), Verificador(error="roto")):
        with pytest.raises(AnuncioRechazado) as error:
            _anunciar(Anuncios(verificador))
        assert error.value.motivo == "config"


# --- firmar en la página (E4, E5, RF-03)


def test_spec0015_firmar_en_la_pagina(anuncios: Anuncios, alex: Autenticador) -> None:
    _anunciar(anuncios)
    assert _firmar(anuncios, alex) == "alex"
    assert anuncios.firmante(SOLICITUD) == (True, "alex")
    assert anuncios.vista(SOLICITUD).firmante == "alex"


@pytest.mark.parametrize("algoritmo", [-7, -8, -257])
def test_spec0015_cada_algoritmo_firma(tmp_path: Path, reloj: Reloj, algoritmo: int) -> None:
    """Movida de SPEC-0014 (`Verificador.verificar`, retirado): ES256, Ed25519 y RS256."""
    autenticador = Autenticador(algoritmo, usuario="bea")
    ruta = escribir_configuracion(tmp_path, autenticador, origenes=(ORIGEN_PAGINA,))
    anuncios = Anuncios(Verificador(cargar(ruta), reloj=reloj), reloj=reloj)
    _anunciar(anuncios)
    assert _firmar(anuncios, autenticador) == "bea"


def test_spec0015_cross_origin_falso_vale(anuncios: Anuncios, alex: Autenticador) -> None:
    _anunciar(anuncios)
    assert _firmar(anuncios, alex, cross=False) == "alex"


@pytest.mark.parametrize("origen", [ORIGEN, "https://atacante.example", "http://localhost:9999"])
def test_spec0015_firma_de_otro_origen(anuncios: Anuncios, alex: Autenticador, origen: str) -> None:
    """E5: el dashboard incluido. Passkey y desafío correctos no alcanzan."""
    _anunciar(anuncios)
    with pytest.raises(FirmaInvalida) as error:
        _firmar(anuncios, alex, origen=origen)
    assert error.value.motivo == "origen"
    assert anuncios.firmante(SOLICITUD) == (True, None)


@pytest.mark.parametrize(
    ("alterar", "motivo"),
    [
        ({"romper_firma": True}, "firma"),
        ({"rp_id": "atacante.example"}, "firma"),
        ({"banderas": UP}, "firma"),
        ({"banderas": UV}, "firma"),
        ({"tipo": "webauthn.create"}, "firma"),
        ({"cross": True}, "firma"),
    ],
)
def test_spec0015_firma_que_no_vale(
    anuncios: Anuncios, alex: Autenticador, alterar: dict[str, Any], motivo: str
) -> None:
    _anunciar(anuncios)
    with pytest.raises(FirmaInvalida) as error:
        _firmar(anuncios, alex, **alterar)
    assert error.value.motivo == motivo


def test_spec0015_firma_de_otro_anuncio(anuncios: Anuncios, alex: Autenticador) -> None:
    _anunciar(anuncios)
    _anunciar(anuncios, "t" * 32, valores={"owner": "acme", "repo": "web"})
    otra = alex.firmar_en(anuncios.vista("t" * 32).desafio)
    assert _motivo(anuncios.firmar, SOLICITUD, otra) == "desafio"


def test_spec0015_credencial_desconocida(anuncios: Anuncios) -> None:
    _anunciar(anuncios)
    with pytest.raises(FirmaInvalida) as error:
        _firmar(anuncios, Autenticador(-7))
    assert error.value.motivo == "credencial"


def test_spec0015_ya_firmada(anuncios: Anuncios, alex: Autenticador, ana: Autenticador) -> None:
    _anunciar(anuncios)
    _firmar(anuncios, alex)
    with pytest.raises(FirmaInvalida) as error:
        _firmar(anuncios, ana)
    assert error.value.motivo == "ya-firmada"
    assert anuncios.firmante(SOLICITUD) == (True, "alex")


def test_spec0015_un_rechazo_no_gasta_el_anuncio(anuncios: Anuncios, alex: Autenticador) -> None:
    _anunciar(anuncios)
    with pytest.raises(FirmaInvalida):
        _firmar(anuncios, alex, origen=ORIGEN)
    assert _firmar(anuncios, alex) == "alex"


def test_spec0015_firmar_lo_desconocido_o_vencido(
    anuncios: Anuncios, alex: Autenticador, reloj: Reloj
) -> None:
    asercion = alex.firmar_en(b64url(b"x" * 32))
    assert _motivo(anuncios.firmar, SOLICITUD, asercion) == "desconocida"
    _anunciar(anuncios)
    desafio = anuncios.vista(SOLICITUD).desafio
    reloj.ahora = VENCE + TOLERANCIA + timedelta(seconds=1)
    assert _motivo(anuncios.firmar, SOLICITUD, alex.firmar_en(desafio)) == "desconocida"
    assert _motivo(anuncios.vista, SOLICITUD) == "desconocida"


# --- consumir al ejecutar (E8, P-05)


def test_spec0015_consumir(anuncios: Anuncios, alex: Autenticador) -> None:
    _anunciar(anuncios)
    _firmar(anuncios, alex)
    assert anuncios.consumir(SOLICITUD, "soporte", HUELLA) == "alex"
    assert _motivo(anuncios.consumir, SOLICITUD, "soporte", HUELLA) == "usada"
    assert _motivo(anuncios.vista, SOLICITUD) == "desconocida"


def test_spec0015_consumir_cada_rechazo(
    anuncios: Anuncios, alex: Autenticador, reloj: Reloj
) -> None:
    assert _motivo(anuncios.consumir, None, "soporte", HUELLA) == "sin-firma"
    assert _motivo(anuncios.consumir, SOLICITUD, "soporte", HUELLA) == "desconocida"
    _anunciar(anuncios)
    assert _motivo(anuncios.consumir, SOLICITUD, "soporte", HUELLA) == "sin-firma"
    _firmar(anuncios, alex)
    otra = huella({"accion": ACCION, "metodo": METODO, "valores": {**VALORES, "repo": "web"}})
    assert _motivo(anuncios.consumir, SOLICITUD, "soporte", otra) == "desafio"
    assert _motivo(anuncios.consumir, SOLICITUD, "otro", HUELLA) == "desafio"
    reloj.ahora = VENCE + TOLERANCIA + timedelta(seconds=1)
    assert _motivo(anuncios.consumir, SOLICITUD, "soporte", HUELLA) == "vencida"
    reloj.ahora = VENCE + TOLERANCIA + RETENCION + timedelta(seconds=1)
    assert _motivo(anuncios.consumir, SOLICITUD, "soporte", HUELLA) == "desconocida"


def test_spec0015_tolerancia_al_consumir(
    anuncios: Anuncios, alex: Autenticador, reloj: Reloj
) -> None:
    _anunciar(anuncios)
    _firmar(anuncios, alex)
    reloj.ahora = VENCE + TOLERANCIA - timedelta(seconds=1)
    assert anuncios.consumir(SOLICITUD, "soporte", HUELLA) == "alex"


def test_spec0015_un_rechazo_al_consumir_no_lo_gasta(
    anuncios: Anuncios, alex: Autenticador
) -> None:
    _anunciar(anuncios)
    _firmar(anuncios, alex)
    _motivo(anuncios.consumir, SOLICITUD, "otro", HUELLA)
    assert anuncios.consumir(SOLICITUD, "soporte", HUELLA) == "alex"


def test_spec0015_consumir_sin_configuracion() -> None:
    assert _motivo(Anuncios(Verificador(error="x")).consumir, SOLICITUD, "a", HUELLA) == "config"


def test_spec0015_engano_en_vivo(anuncios: Anuncios, alex: Autenticador) -> None:
    """RF-07 a nivel del módulo: el principal anuncia B (borrar `produccion`). Una firma del
    dashboard no vale; firmada B en la página, solo B se ejecuta."""
    _anunciar(anuncios)
    with pytest.raises(FirmaInvalida):
        _firmar(anuncios, alex, origen=ORIGEN)
    assert _motivo(anuncios.consumir, SOLICITUD, "soporte", HUELLA) == "sin-firma"
    _firmar(anuncios, alex)
    a = huella({"accion": "github.crear_issue", "metodo": "POST", "valores": {"repo": "web"}})
    assert _motivo(anuncios.consumir, SOLICITUD, "soporte", a) == "desafio"
    assert anuncios.consumir(SOLICITUD, "soporte", HUELLA) == "alex"


# --- estado (E11)


def test_spec0015_estado(anuncios: Anuncios, alex: Autenticador) -> None:
    _anunciar(anuncios)
    _anunciar(anuncios, "t" * 32)
    _firmar(anuncios, alex)
    estado = anuncios.estado([ACCION])
    assert (estado.anuncios, estado.firmas) == (2, 1)
    assert estado.pagina == ORIGEN_PAGINA and estado.usuarios == ["alex", "ana"]
    anuncios.consumir(SOLICITUD, "soporte", HUELLA)
    assert (anuncios.estado([ACCION]).anuncios, anuncios.estado([ACCION]).firmas) == (1, 0)
    texto = estado.model_dump_json()
    assert "produccion" not in texto and alex.credencial()["clave_publica"] not in texto


# --- configuración (P-08)


def test_spec0015_config_de_spec0014_se_rechaza(tmp_path: Path, alex: Autenticador) -> None:
    datos = configuracion(alex)
    datos["origenes"] = datos.pop("origenes_pagina")
    ruta = tmp_path / "aprobadores.json"
    ruta.write_text(json.dumps(datos), encoding="utf-8")
    with pytest.raises(ConfiguracionAprobadoresInvalida) as error:
        cargar(ruta)
    assert "origenes_pagina" in str(error.value)


@pytest.mark.parametrize("caso", ["reemplaza_el_archivo", "en_la_raiz", "solo_credenciales"])
def test_spec0015_e9_bloque_fuera_de_la_lista_se_explica(
    tmp_path: Path, alex: Autenticador, caso: str
) -> None:
    """El bloque de `/registro` mal pegado niega todo y dice dónde va, sin citar sus valores."""
    credencial = alex.credencial()
    bloque = {"usuario": "alex", "credenciales": [credencial]}
    base = {"rp_id": "localhost", "origenes_pagina": [ORIGEN_PAGINA], "aprobadores": []}
    datos = {
        "reemplaza_el_archivo": bloque,
        "en_la_raiz": {**base, **bloque},
        "solo_credenciales": {**base, "credenciales": [credencial]},
    }[caso]
    ruta = tmp_path / "aprobadores.json"
    ruta.write_text(json.dumps(datos), encoding="utf-8")
    with pytest.raises(ConfiguracionAprobadoresInvalida) as error:
        cargar(ruta)
    mensaje = str(error.value)
    assert "dentro de la lista `aprobadores`" in mensaje
    for valor in ("alex", credencial["id"], credencial["clave_publica"]):
        assert valor not in mensaje


def test_spec0015_config_sin_aprobadores(tmp_path: Path, alex: Autenticador) -> None:
    """Para la primera vez: carga, nadie puede firmar."""
    ruta = tmp_path / "aprobadores.json"
    ruta.write_text(
        json.dumps({"rp_id": "localhost", "origenes_pagina": [ORIGEN_PAGINA]}), encoding="utf-8"
    )
    anuncios = Anuncios(Verificador(cargar(ruta), reloj=lambda: AHORA), reloj=lambda: AHORA)
    _anunciar(anuncios)
    assert anuncios.vista(SOLICITUD).credenciales == []
    with pytest.raises(FirmaInvalida) as error:
        _firmar(anuncios, alex)
    assert error.value.motivo == "credencial"


def test_spec0015_config_con_nombre_de_passkey(tmp_path: Path, alex: Autenticador) -> None:
    datos = configuracion(alex, origenes=(ORIGEN_PAGINA,))
    datos["aprobadores"][0]["credenciales"][0]["nombre"] = "Windows Hello"
    ruta = tmp_path / "aprobadores.json"
    ruta.write_text(json.dumps(datos), encoding="utf-8")
    assert cargar(ruta).origenes_pagina == (ORIGEN_PAGINA,)


# --- registro (E9, P-09)


@pytest.fixture
def registro(tmp_path: Path, alex: Autenticador, reloj: Reloj) -> Registro:
    ruta = escribir_configuracion(tmp_path, alex, origenes=(ORIGEN_PAGINA,))
    return Registro(Verificador(cargar(ruta)), reloj=reloj)


@pytest.mark.parametrize("algoritmo", [-7, -8, -257])
def test_spec0015_registro(tmp_path: Path, registro: Registro, algoritmo: int) -> None:
    nuevo = Autenticador(algoritmo, usuario="bea")
    reto = registro.desafio("bea", " Windows Hello ")
    assert reto.usuario == "bea" and reto.nombre == "Windows Hello" and reto.rp_id == "localhost"
    bloque = registro.registrar(PedidoRegistro.model_validate(nuevo.registro_en(reto)))
    assert bloque == {
        "usuario": "bea",
        "credenciales": [{**nuevo.credencial(), "nombre": "Windows Hello"}],
    }
    # El bloque se pega tal cual en APROBADORES_CONFIG y carga.
    datos = {"rp_id": "localhost", "origenes_pagina": [ORIGEN_PAGINA], "aprobadores": [bloque]}
    ruta = tmp_path / "con-bea.json"
    ruta.write_text(json.dumps(datos), encoding="utf-8")
    assert nuevo.id in cargar(ruta).credenciales


def test_spec0015_usuario_id_fijo(registro: Registro) -> None:
    assert registro.desafio("bea", "a").usuario_id == registro.desafio("bea", "b").usuario_id
    assert registro.desafio("bea", "a").usuario_id != registro.desafio("ana", "a").usuario_id


def _rechazo_registro(funcion: Any, *argumentos: Any) -> str:
    with pytest.raises(RegistroRechazado) as error:
        funcion(*argumentos)
    return error.value.motivo


def test_spec0015_registro_rechazos(registro: Registro, reloj: Reloj) -> None:
    nuevo = Autenticador(-7, usuario="bea")
    assert _rechazo_registro(registro.desafio, "bea", "con​invisible") == "nombre"
    assert _rechazo_registro(registro.desafio, "bea", "   ") == "nombre"

    def pedido(**alterar: Any) -> PedidoRegistro:
        return PedidoRegistro.model_validate(
            nuevo.registro_en(registro.desafio("bea", "x"), **alterar)
        )

    assert _rechazo_registro(registro.registrar, pedido(origen=ORIGEN)) == "origen"
    assert _rechazo_registro(registro.registrar, pedido(tipo="webauthn.get")) == "registro"
    roto = pedido().model_copy(update={"algoritmo": -8})
    assert _rechazo_registro(registro.registrar, roto) == "registro"
    # El desafío vale una vez.
    bueno = pedido()
    registro.registrar(bueno)
    assert _rechazo_registro(registro.registrar, bueno) == "desconocido"
    # Y vence a los 5 minutos.
    viejo = pedido()
    reloj.ahora = AHORA + timedelta(minutes=5, seconds=1)
    assert _rechazo_registro(registro.registrar, viejo) == "desconocido"


def test_spec0015_registro_tope_y_config(tmp_path: Path, alex: Autenticador) -> None:
    ruta = escribir_configuracion(tmp_path, alex, origenes=(ORIGEN_PAGINA,))
    registro = Registro(Verificador(cargar(ruta)), maximo=2)
    registro.desafio("bea", "a")
    registro.desafio("bea", "b")
    assert _rechazo_registro(registro.desafio, "bea", "c") == "tope"
    assert _rechazo_registro(Registro(Verificador()).desafio, "bea", "a") == "config"
    assert _rechazo_registro(Registro(Verificador(error="x")).desafio, "bea", "a") == "config"


# --- RF-06: nada de la aserción en el log


def test_spec0015_nada_de_la_firma_en_el_log(
    anuncios: Anuncios, alex: Autenticador, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    _anunciar(anuncios)
    asercion = alex.firmar_en(anuncios.vista(SOLICITUD).desafio)
    anuncios.firmar(SOLICITUD, asercion)
    anuncios.consumir(SOLICITUD, "soporte", HUELLA)
    for valor in (asercion.firma, asercion.cliente, asercion.autenticador, "produccion"):
        assert valor not in caplog.text
