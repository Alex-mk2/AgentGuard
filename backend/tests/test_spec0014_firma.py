"""SPEC-0014, `app/firma`: huella, desafío, WebAuthn, configuración y verificador (RF-03, RF-04,
RF-06, E2, E13, D-03). Sin navegador ni autenticador real: `tests/firma_util.Autenticador`."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.firma import (
    Asercion,
    ClaveInvalida,
    ConfiguracionAprobadoresInvalida,
    FirmaNoVerifica,
    Verificador,
    b64url,
    cargar,
    de_b64url,
    desafio,
    huella,
    verificar_registro,
)
from tests.firma_util import (
    ORIGEN,
    Autenticador,
    configuracion,
    escribir_configuracion,
)

AHORA = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
VENCE = AHORA + timedelta(minutes=5)
HUELLA = huella({"accion": "github.borrar_repo", "metodo": "DELETE", "valores": {"repo": "x"}})
SOLICITUD = "s" * 32


@pytest.fixture(scope="module")
def es256() -> Autenticador:
    return Autenticador(-7)


def _verificador(tmp_path: Path, *autenticadores: Autenticador) -> Verificador:
    return Verificador(
        cargar(escribir_configuracion(tmp_path, *autenticadores)), reloj=lambda: AHORA
    )


# --- huella y desafío (RF-03, P-02)


def test_spec0014_huella_no_cambia() -> None:
    """La huella de SPEC-0006 se movió a `app.firma` sin cambios: el vector queda fijo."""
    datos = {"accion": "demo.eco", "metodo": "POST", "valores": {"texto": "ñandú", "n": 3}}
    # Calculado con la `huella()` de `aprobacion/huella.py` en main, antes de moverla.
    assert huella(datos).hex() == (
        "6645c06f2aed3daa6034d7da6d04759446544f766ae8837417434ddbfcbf485f"
    )


def test_spec0014_aprobacion_usa_la_misma_huella() -> None:
    from app.aprobacion.huella import huella as de_aprobacion

    assert de_aprobacion is huella


def test_spec0014_desafio_cambia_con_cada_campo() -> None:
    base = desafio(HUELLA, "demo", SOLICITUD, VENCE)
    assert base == desafio(HUELLA, "demo", SOLICITUD, VENCE)
    otros = {
        desafio(huella({"accion": "otra"}), "demo", SOLICITUD, VENCE),
        desafio(HUELLA, "otro", SOLICITUD, VENCE),
        desafio(HUELLA, "demo", "t" * 32, VENCE),
        desafio(HUELLA, "demo", SOLICITUD, VENCE + timedelta(seconds=1)),
    }
    assert base not in otros and len(otros) == 4


def test_spec0014_desafio_al_segundo_y_en_utc() -> None:
    con_micro = VENCE.replace(microsecond=123456)
    otra_zona = VENCE.astimezone(datetime.now().astimezone().tzinfo)
    assert desafio(HUELLA, "demo", SOLICITUD, con_micro) == desafio(
        HUELLA, "demo", SOLICITUD, VENCE
    )
    assert desafio(HUELLA, "demo", SOLICITUD, otra_zona) == desafio(
        HUELLA, "demo", SOLICITUD, VENCE
    )
    with pytest.raises(ValueError):
        desafio(HUELLA, "demo", SOLICITUD, VENCE.replace(tzinfo=None))


# SPEC-0015 (cambio intencional): `Verificador.verificar` y `FirmaAprobacion` se retiraron. La
# firma ya no viaja con la acción: la verifica `Anuncios.firmar` en la página del broker y el
# consumo al ejecutar es `Anuncios.consumir`. Cada caso de aquí (algoritmos, tolerancia, cada
# motivo, otro origen, otra cosa firmada, usada una vez, un rechazo que no gasta) está en
# `test_spec0015_anuncios.py`.


# --- formas y topes


def test_spec0014_base64url_con_tope() -> None:
    assert de_b64url(b64url(b"hola"), 10) == b"hola"
    with pytest.raises(ValueError):
        de_b64url(b64url(b"x" * 100), 10)
    with pytest.raises(ValueError):
        de_b64url("a+b/", 10)


# --- configuración (P-07, E4)


def test_spec0014_config_valida(tmp_path: Path) -> None:
    autenticadores = [Autenticador(-7), Autenticador(-8, usuario="ana"), Autenticador(-257)]
    aprobadores = cargar(escribir_configuracion(tmp_path, *autenticadores))
    assert aprobadores.cantidad == 2
    assert set(aprobadores.credenciales) == {a.id for a in autenticadores}
    assert aprobadores.origenes == frozenset({ORIGEN})


def _escribir(tmp_path: Path, datos: Any) -> Path:
    ruta = tmp_path / "aprobadores.json"
    ruta.write_text(datos if isinstance(datos, str) else json.dumps(datos), encoding="utf-8")
    return ruta


def _invalida(tmp_path: Path, datos: Any) -> str:
    with pytest.raises(ConfiguracionAprobadoresInvalida) as error:
        cargar(_escribir(tmp_path, datos))
    return str(error.value)


def test_spec0014_config_invalida_cada_forma(tmp_path: Path, es256: Autenticador) -> None:
    base = configuracion(es256)
    credencial = base["aprobadores"][0]["credenciales"][0]
    casos: list[Any] = [
        "{no es json",
        [],
        {**base, "extra": 1},
        {**base, "origenes_pagina": ["http://atacante.example"]},
        {**base, "origenes_pagina": []},
        {**base, "rp_id": "Con Espacios"},
        {**base, "aprobadores": base["aprobadores"] * 2},
        {
            **base,
            "aprobadores": [
                {"usuario": "otro", "credenciales": [credencial]},
                *base["aprobadores"],
            ],
        },
        {
            **base,
            "aprobadores": [
                {"usuario": "alex", "credenciales": [{**credencial, "algoritmo": -257}]}
            ],
        },
        {
            **base,
            "aprobadores": [
                {"usuario": "alex", "credenciales": [{**credencial, "clave_publica": "#" * 60}]}
            ],
        },
        {
            **base,
            "aprobadores": [
                {"usuario": "alex", "credenciales": [{**credencial, "clave_publica": "QUFB" * 20}]}
            ],
        },
    ]
    for datos in casos:
        _invalida(tmp_path, datos)
    with pytest.raises(ConfiguracionAprobadoresInvalida):
        cargar(tmp_path / "no-existe.json")


def test_spec0014_config_invalida_no_cita_valores(tmp_path: Path, es256: Autenticador) -> None:
    base = configuracion(es256)
    marca = "VALOR-SECRETO-QUE-NO-DEBE-APARECER"
    for datos in [
        {**base, "rp_id": marca},
        {**base, "origenes_pagina": [marca]},
        {**base, "aprobadores": [{"usuario": marca, "credenciales": []}]},
    ]:
        assert marca not in _invalida(tmp_path, datos)


def test_spec0014_config_demasiado_grande(tmp_path: Path) -> None:
    assert "grande" in _invalida(tmp_path, " " * 300_000)


# --- estado (E12)


def test_spec0014_estado_sin_claves(tmp_path: Path, es256: Autenticador) -> None:
    verificador = _verificador(tmp_path, es256)
    estado = verificador.estado(["github.borrar_repo"])
    texto = estado.model_dump_json()
    assert estado.verificada and estado.aprobadores == 1
    assert estado.credenciales == [es256.id]
    assert estado.acciones_siempre == ["github.borrar_repo"]
    assert es256.credencial()["clave_publica"] not in texto


def test_spec0014_estado_apagado_y_roto() -> None:
    apagado = Verificador().estado(["github.borrar_repo"])
    assert not apagado.verificada and apagado.acciones_siempre == [] and apagado.error is None
    roto = Verificador(error="APROBADORES_CONFIG no es JSON válido").estado(["x"])
    assert not roto.verificada and roto.error and roto.acciones_siempre == ["x"]


# --- registro (P-06)


@pytest.mark.parametrize("algoritmo", [-7, -8, -257])
def test_spec0014_registro_valido(algoritmo: int) -> None:
    autenticador = Autenticador(algoritmo)
    reto = b"r" * 32
    datos = autenticador.registro(reto)
    clave = verificar_registro(
        autenticador.spki, algoritmo, de_b64url(datos["cliente"], 4096), reto, frozenset({ORIGEN})
    )
    assert clave is not None


def test_spec0014_registro_invalido(es256: Autenticador) -> None:
    reto, origenes = b"r" * 32, frozenset({ORIGEN})

    def cliente(**alterar: Any) -> bytes:
        return de_b64url(es256.registro(reto, **alterar)["cliente"], 4096)

    with pytest.raises(FirmaNoVerifica) as error:
        verificar_registro(es256.spki, -7, cliente(), b"otro" * 8, origenes)
    assert error.value.motivo == "desafio"
    for alterado in (cliente(tipo="webauthn.get"), cliente(origen="https://otro.example")):
        with pytest.raises(FirmaNoVerifica):
            verificar_registro(es256.spki, -7, alterado, reto, origenes)
    with pytest.raises(ClaveInvalida):
        verificar_registro(es256.spki, -8, cliente(), reto, origenes)
    with pytest.raises(ClaveInvalida):
        verificar_registro(b"no es una clave", -7, cliente(), reto, origenes)
    debil = rsa.generate_private_key(public_exponent=65537, key_size=1024).public_key()
    spki = debil.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    with pytest.raises(ClaveInvalida):
        verificar_registro(spki, -257, cliente(), reto, origenes)  # menos de 2048 bits


def test_spec0014_asercion_es_la_forma_comun(es256: Autenticador) -> None:
    datos = es256.asercion(b"x" * 32)
    assert Asercion.model_validate(datos).credencial == es256.id


def test_spec0014_cryptography_solo_en_firma() -> None:
    """P-09: la dependencia nueva la importa solo `app/firma` (como `httpx` en la salida).

    SPEC-0016 P-01 suma `app/pki`, que la usa para los certificados del canal (cambio
    intencional)."""
    import ast

    app = Path(__file__).resolve().parents[1] / "app"
    infractores = []
    for archivo in app.rglob("*.py"):
        if archivo.relative_to(app).parts[0] in ("firma", "pki"):
            continue
        for nodo in ast.walk(ast.parse(archivo.read_text(encoding="utf-8"))):
            nombres = (
                [a.name for a in nodo.names]
                if isinstance(nodo, ast.Import)
                else [nodo.module or ""]
                if isinstance(nodo, ast.ImportFrom)
                else []
            )
            if any(n.split(".")[0] == "cryptography" for n in nombres):
                infractores.append(str(archivo.relative_to(app)))
    assert infractores == []
