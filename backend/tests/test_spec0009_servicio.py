"""SPEC-0009 H1, H5: ingreso, sesiones, vencimientos y límites, con almacén en memoria y relojes
falsos (nadie espera)."""

import hashlib
import logging
from datetime import datetime, timedelta

import pytest

from app.identidad import claves
from app.identidad.servicio import (
    Bloqueado,
    CredencialesInvalidas,
    Identidad,
    Limites,
)
from tests.dobles.personas import AlmacenPersonasMemoria
from tests.identidad_util import CLAVE, INICIO, crear_cuenta, identidad_de_prueba


class Relojes:
    def __init__(self) -> None:
        self.ahora = INICIO
        self.segundos = 1000.0

    def avanzar(self, delta: timedelta) -> None:
        self.ahora += delta
        self.segundos += delta.total_seconds()

    def fecha(self) -> datetime:
        return self.ahora

    def monotono(self) -> float:
        return self.segundos


@pytest.fixture
def relojes() -> Relojes:
    return Relojes()


@pytest.fixture
def almacen() -> AlmacenPersonasMemoria:
    almacen = AlmacenPersonasMemoria()
    crear_cuenta(almacen, "ana", "aprobador")
    crear_cuenta(almacen, "luis", "lector")
    return almacen


@pytest.fixture
def identidad(almacen: AlmacenPersonasMemoria, relojes: Relojes) -> Identidad:
    return identidad_de_prueba(
        almacen, sembrar=False, reloj=relojes.fecha, monotono=relojes.monotono
    )


async def test_spec0009_e1_ingreso_correcto(identidad: Identidad) -> None:
    cookie = await identidad.ingresar("ana", CLAVE, "10.0.0.1")
    persona = await identidad.persona(cookie)
    assert persona is not None and (persona.usuario, persona.rol) == ("ana", "aprobador")


@pytest.mark.parametrize(
    ("usuario", "clave"),
    [("ana", "otra-clave-cualquiera"), ("nadie", CLAVE), ("NO VALIDO", CLAVE)],
    ids=["clave-erronea", "usuario-inexistente", "usuario-imposible"],
)
async def test_spec0009_e1_credenciales_invalidas_iguales(
    identidad: Identidad, usuario: str, clave: str
) -> None:
    with pytest.raises(CredencialesInvalidas):
        await identidad.ingresar(usuario, clave, "10.0.0.1")


async def test_spec0009_e1_cuenta_desactivada_no_entra(
    identidad: Identidad, almacen: AlmacenPersonasMemoria
) -> None:
    crear_cuenta(almacen, "eva", activa=False)
    with pytest.raises(CredencialesInvalidas):
        await identidad.ingresar("eva", CLAVE, "10.0.0.1")


async def test_spec0009_e1_usuario_inexistente_cuesta_lo_mismo(
    identidad: Identidad, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sin cuenta igual se calcula scrypt (contra el relleno): el tiempo no delata quién existe."""
    calculos: list[str] = []
    original = claves.verificar

    def contar(clave: str, guardado: str) -> bool:
        calculos.append(guardado.split("$")[1])
        return original(clave, guardado)

    monkeypatch.setattr(claves, "verificar", contar)
    for usuario in ("ana", "nadie", "NO VALIDO"):
        with pytest.raises(CredencialesInvalidas):
            await identidad.ingresar(usuario, "otra-clave-cualquiera", "10.0.0.1")
    assert calculos == ["10", "10", "10"]  # uno por intento, con los mismos parámetros


async def test_spec0009_e2_la_base_guarda_solo_el_hash(
    identidad: Identidad, almacen: AlmacenPersonasMemoria
) -> None:
    cookie = await identidad.ingresar("ana", CLAVE, "10.0.0.1")
    assert list(almacen.sesiones) == [hashlib.sha256(cookie.encode()).digest()]
    assert len(cookie) == 43


async def test_spec0009_e3_vence_sin_uso(identidad: Identidad, relojes: Relojes) -> None:
    cookie = await identidad.ingresar("ana", CLAVE, "10.0.0.1")
    relojes.avanzar(timedelta(minutes=29))
    assert await identidad.persona(cookie) is not None  # renueva el uso
    relojes.avanzar(timedelta(minutes=29))
    assert await identidad.persona(cookie) is not None
    relojes.avanzar(timedelta(minutes=31))
    assert await identidad.persona(cookie) is None


async def test_spec0009_e3_vence_a_las_12_horas_aunque_se_use(
    identidad: Identidad, relojes: Relojes
) -> None:
    cookie = await identidad.ingresar("ana", CLAVE, "10.0.0.1")
    for _ in range(35):  # cada 20 minutos durante 11 h 40 min
        relojes.avanzar(timedelta(minutes=20))
        assert await identidad.persona(cookie) is not None
    relojes.avanzar(timedelta(minutes=20))
    assert await identidad.persona(cookie) is None


async def test_spec0009_e4_salir_cierra_la_sesion(identidad: Identidad) -> None:
    cookie = await identidad.ingresar("ana", CLAVE, "10.0.0.1")
    await identidad.salir(cookie)
    assert await identidad.persona(cookie) is None


@pytest.mark.parametrize(
    "cambio",
    [{"rol": "lector"}, {"activa": False}, {"clave": "otro-hash"}],
    ids=["rol", "desactivar", "clave"],
)
async def test_spec0009_e15_cambiar_la_cuenta_cierra_sus_sesiones(
    identidad: Identidad,
    almacen: AlmacenPersonasMemoria,
    relojes: Relojes,
    cambio: dict[str, object],
) -> None:
    de_ana = await identidad.ingresar("ana", CLAVE, "10.0.0.1")
    de_luis = await identidad.ingresar("luis", CLAVE, "10.0.0.1")
    assert await almacen.cambiar("ana", relojes.ahora, **cambio)  # type: ignore[arg-type]
    assert await identidad.persona(de_ana) is None
    assert await identidad.persona(de_luis) is not None  # las de otros siguen


@pytest.mark.parametrize(
    "cookie",
    [None, "", "corta", "x" * 44, "ñ" * 43, "a" * 42 + "="],
    ids=["ninguna", "vacia", "corta", "larga", "no-ascii", "caracter-invalido"],
)
async def test_spec0009_cookie_con_otra_forma_no_llega_a_la_base(
    identidad: Identidad, almacen: AlmacenPersonasMemoria, cookie: str | None
) -> None:
    assert await identidad.persona(cookie) is None
    assert almacen.consultas == 0


async def test_spec0009_e17_cinco_fallos_bloquean_al_usuario(
    identidad: Identidad, relojes: Relojes
) -> None:
    for _ in range(5):
        with pytest.raises(CredencialesInvalidas):
            await identidad.ingresar("ana", "otra-clave-cualquiera", "10.0.0.1")
    with pytest.raises(Bloqueado) as bloqueo:
        await identidad.ingresar("ana", CLAVE, "10.0.0.2")  # aunque sea correcta y de otra IP
    assert bloqueo.value.segundos == 15 * 60
    # Los demás usuarios siguen entrando.
    assert await identidad.ingresar("luis", CLAVE, "10.0.0.2")
    relojes.avanzar(timedelta(minutes=15, seconds=1))
    assert await identidad.ingresar("ana", CLAVE, "10.0.0.2")


async def test_spec0009_e17_la_ventana_es_deslizante(
    identidad: Identidad, relojes: Relojes
) -> None:
    for _ in range(4):
        with pytest.raises(CredencialesInvalidas):
            await identidad.ingresar("ana", "otra-clave-cualquiera", "10.0.0.1")
    relojes.avanzar(timedelta(minutes=16))  # los 4 fallos salen de la ventana
    with pytest.raises(CredencialesInvalidas):
        await identidad.ingresar("ana", "otra-clave-cualquiera", "10.0.0.1")
    assert await identidad.ingresar("ana", CLAVE, "10.0.0.1")


async def test_spec0009_e17_un_ingreso_correcto_limpia_los_fallos(identidad: Identidad) -> None:
    for _ in range(4):
        with pytest.raises(CredencialesInvalidas):
            await identidad.ingresar("ana", "otra-clave-cualquiera", "10.0.0.1")
    await identidad.ingresar("ana", CLAVE, "10.0.0.1")
    for _ in range(4):
        with pytest.raises(CredencialesInvalidas):
            await identidad.ingresar("ana", "otra-clave-cualquiera", "10.0.0.1")
    assert await identidad.ingresar("ana", CLAVE, "10.0.0.1")


async def test_spec0009_e17_veinte_fallos_bloquean_la_ip(identidad: Identidad) -> None:
    for i in range(20):  # usuarios distintos: ninguno llega a 5
        with pytest.raises(CredencialesInvalidas):
            await identidad.ingresar(f"usuario{i}", "otra-clave-cualquiera", "10.0.0.9")
    with pytest.raises(Bloqueado):
        await identidad.ingresar("ana", CLAVE, "10.0.0.9")
    assert await identidad.ingresar("ana", CLAVE, "10.0.0.10")


async def test_spec0009_e17_los_contadores_no_crecen_sin_fin(
    almacen: AlmacenPersonasMemoria, relojes: Relojes
) -> None:
    identidad = identidad_de_prueba(
        almacen,
        sembrar=False,
        reloj=relojes.fecha,
        monotono=relojes.monotono,
        limites=Limites(fallos_ip=10_000, max_claves=50),
    )
    for i in range(200):
        with pytest.raises(CredencialesInvalidas):
            await identidad.ingresar(f"usuario{i}", "otra-clave-cualquiera", f"10.1.{i}.1")
    assert len(identidad.por_usuario.contadores) <= 50
    assert len(identidad.por_ip.contadores) <= 50


async def test_spec0009_rf03_ni_clave_ni_sesion_en_el_log(
    identidad: Identidad, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    cookie = await identidad.ingresar("ana", CLAVE, "10.0.0.1")
    with pytest.raises(CredencialesInvalidas):
        await identidad.ingresar("ana", "clave-equivocada-123", "10.0.0.1")
    # Alguien escribe su clave en el campo del usuario: no queda en el log.
    with pytest.raises(CredencialesInvalidas):
        await identidad.ingresar("mi-clave-secreta", CLAVE, "10.0.0.1")
    for valor in (CLAVE, "clave-equivocada-123", cookie, "mi-clave-secreta", "10.0.0.1"):
        assert valor not in caplog.text
    assert "resultado=ingreso" in caplog.text


async def test_spec0009_e12_hay_cuentas(identidad: Identidad) -> None:
    assert await identidad.hay_cuentas()
    assert not await identidad_de_prueba(sembrar=False).hay_cuentas()
