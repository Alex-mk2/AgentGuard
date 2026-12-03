"""SPEC-0011 H1 a H3: `FuenteVault` contra un gestor falso. Lectura KV v2, caché con `ttl_s`,
rotación, falla cerrado, lectura única concurrente, AppRole y renovación. Sin red y sin dormir."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.egresos.dlp import Dlp
from app.secretos import EjecutorLocal, FuenteVault, leer_credenciales
from app.secretos.config_vault import ConfiguracionVaultInvalida
from app.secretos.vault import ESPERA_LOGIN_MAX_S, NO_RESPONDE, REINTENTO_FALTANTES_S, SIN_ACCESO
from tests.egresos_util import salida_prueba
from tests.vault_util import (
    ROLE_ID,
    SECRET_ID,
    VALOR_ECO,
    VALOR_GITHUB,
    VALOR_ROTADO,
    GestorFalso,
    Reloj,
    fuente,
)


def correr[T](paso: Callable[[], Awaitable[T]]) -> T:
    return asyncio.run(paso())  # type: ignore[arg-type]


def valor(secreto: SecretStr | None) -> str | None:
    return secreto.get_secret_value() if secreto is not None else None


async def iniciada(f: FuenteVault) -> FuenteVault:
    await f.ciclo()  # login + lectura de todos, sin la tarea de fondo
    return f


# --- H1: lectura -------------------------------------------------------------------------------


def test_spec0011_e1_lee_por_convencion_y_con_rutas_explicitas() -> None:
    gestor = GestorFalso()
    gestor.kv["otra/ruta"] = {"token": VALOR_ROTADO}

    async def paso() -> tuple[str | None, str | None]:
        f = await iniciada(
            fuente(gestor, rutas={"github_token": {"ruta": "otra/ruta", "clave": "token"}})
        )
        return valor(await f.obtener("github_token")), valor(await f.obtener("eco_key"))

    assert correr(paso) == (VALOR_ROTADO, VALOR_ECO)
    vistas = {p.url.path for p in gestor.vistas}
    assert "/v1/agentguard/data/otra/ruta" in vistas
    assert "/v1/agentguard/data/eco_key" in vistas


def test_spec0011_e2_el_token_va_en_x_vault_token_y_el_login_con_approle() -> None:
    gestor = GestorFalso()
    correr(lambda: iniciada(fuente(gestor)))
    login, *lecturas = gestor.vistas
    assert login.url.path == "/v1/auth/approle/login"
    assert "x-vault-token" not in login.headers
    assert all(p.headers["x-vault-token"] == "token-falso-0001" for p in lecturas)
    assert all("authorization" not in p.headers for p in gestor.vistas)


def test_spec0011_un_nombre_no_declarado_no_va_al_gestor() -> None:
    gestor = GestorFalso()

    async def paso() -> SecretStr | None:
        f = await iniciada(fuente(gestor))
        return await f.obtener("cualquier_otro")

    assert correr(paso) is None
    assert "cualquier_otro" not in gestor.lecturas


@pytest.mark.parametrize(
    "kv",
    [
        {},  # el secreto no está
        {"github_token": {"otra_clave": VALOR_GITHUB}},  # falta la clave
        {"github_token": {"valor": "zq7x"}},  # < 8 caracteres
        {"github_token": {"valor": "zq7x-uno\nzq7x-dos"}},
        {"github_token": {"valor": 12345678}},  # no es texto
    ],
)
def test_spec0011_casos_borde_no_cargado(
    kv: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    gestor = GestorFalso()
    gestor.kv = {**kv, "eco_key": {"valor": VALOR_ECO}}

    async def paso() -> FuenteVault:
        return await iniciada(fuente(gestor))

    f = correr(paso)
    assert f.nombres() == {"eco_key"}
    estado = f.estado()
    assert estado.no_leidos == ["github_token"]
    assert estado.alcanzable is True
    assert "zq7x" not in caplog.text


@pytest.mark.parametrize(
    "respuesta",
    [
        httpx.Response(200, content=b"no es json"),
        httpx.Response(200, content=b"x" * (70 * 1024)),
        httpx.Response(500, json={"errors": ["interno"]}),
        httpx.Response(200, json={"data": "rara"}),
    ],
)
def test_spec0011_respuesta_rara_o_enorme_es_falla(respuesta: httpx.Response) -> None:
    gestor = GestorFalso()
    gestor.forzada = respuesta
    f = correr(lambda: iniciada(fuente(gestor)))
    assert f.nombres() == frozenset()


# --- H2: caché y rotación ----------------------------------------------------------------------


def test_spec0011_e5_cache_vigente_no_vuelve_al_gestor() -> None:
    gestor, reloj = GestorFalso(), Reloj()

    async def paso() -> None:
        f = await iniciada(fuente(gestor, reloj))
        reloj.avanzar(299)
        for _ in range(5):
            assert valor(await f.obtener("github_token")) == VALOR_GITHUB

    correr(paso)
    assert gestor.lecturas["github_token"] == 1


def test_spec0011_e5_rotacion_llega_en_ttl_sin_reiniciar() -> None:
    gestor, reloj = GestorFalso(), Reloj()

    async def paso() -> tuple[str | None, str | None, int, int]:
        f = await iniciada(fuente(gestor, reloj, ttl_s=60))
        version = f.version
        gestor.kv["github_token"] = {"valor": VALOR_ROTADO}
        antes = valor(await f.obtener("github_token"))  # caché vigente: el valor anterior
        reloj.avanzar(60)
        despues = valor(await f.obtener("github_token"))
        return antes, despues, version, f.version

    antes, despues, version_antes, version_despues = correr(paso)
    assert antes == VALOR_GITHUB
    assert despues == VALOR_ROTADO
    assert version_despues == version_antes + 1


def test_spec0011_e5_releer_el_mismo_valor_no_sube_la_version() -> None:
    gestor, reloj = GestorFalso(), Reloj()

    async def paso() -> tuple[int, int]:
        f = await iniciada(fuente(gestor, reloj))
        version = f.version
        reloj.avanzar(301)
        await f.obtener("github_token")
        return version, f.version

    antes, despues = correr(paso)
    assert antes == despues == 2  # un valor nuevo por cada secreto al iniciar


def test_spec0011_e6_el_valor_rotado_sigue_en_el_dlp_y_se_limpia() -> None:
    gestor, reloj = GestorFalso(), Reloj()
    dlp = Dlp()

    async def paso() -> tuple[bytes, ...]:
        f = await iniciada(fuente(gestor, reloj))
        ejecutor = EjecutorLocal(f, salida_prueba(dlp=dlp))
        await ejecutor.preparar()
        gestor.kv["github_token"] = {"valor": VALOR_ROTADO}
        reloj.avanzar(301)
        await f.obtener("github_token")
        return await ejecutor.formas()

    formas = correr(paso)
    assert VALOR_GITHUB.encode() in formas  # el anterior no se quita
    assert VALOR_ROTADO.encode() in formas
    assert dlp.contiene_secreto([f"x {VALOR_GITHUB} y"])
    assert dlp.contiene_secreto([f"x {VALOR_ROTADO} y"])


def test_spec0011_e9_formas_lee_solo_la_cache() -> None:
    gestor, reloj = GestorFalso(), Reloj()

    async def paso() -> None:
        f = await iniciada(fuente(gestor, reloj))
        ejecutor = EjecutorLocal(f, salida_prueba())
        reloj.avanzar(301)  # caché vencida
        gestor.caido = True
        await ejecutor.formas()  # no espera ni falla por el gestor

    correr(paso)
    assert gestor.total_lecturas() == 2  # solo las del inicio


# --- H3: falla cerrado --------------------------------------------------------------------------


def test_spec0011_e8_gestor_caido_con_cache_vencida_no_usa_el_valor_viejo() -> None:
    gestor, reloj = GestorFalso(), Reloj()

    async def paso() -> tuple[SecretStr | None, SecretStr | None, FuenteVault]:
        f = await iniciada(fuente(gestor, reloj))
        gestor.caido = True
        vigente = await f.obtener("github_token")  # con caché vigente sigue andando
        reloj.avanzar(301)
        vencido = await f.obtener("github_token")
        return vigente, vencido, f

    vigente, vencido, f = correr(paso)
    assert valor(vigente) == VALOR_GITHUB
    assert vencido is None
    assert "github_token" not in f.nombres()
    estado = f.estado()
    assert estado.alcanzable is False and estado.error == NO_RESPONDE


def test_spec0011_e10_tras_una_falla_espera_5_s() -> None:
    gestor, reloj = GestorFalso(), Reloj()
    gestor.kv.pop("github_token")

    async def paso() -> list[int]:
        f = await iniciada(fuente(gestor, reloj))
        cuentas = [gestor.lecturas["github_token"]]
        for _ in range(3):
            await f.obtener("github_token")
        cuentas.append(gestor.lecturas["github_token"])
        reloj.avanzar(5)
        await f.obtener("github_token")
        cuentas.append(gestor.lecturas["github_token"])
        return cuentas

    assert correr(paso) == [1, 1, 2]


def test_spec0011_lectura_unica_con_muchas_acciones_a_la_vez() -> None:
    gestor, reloj = GestorFalso(), Reloj()

    async def paso() -> list[SecretStr | None]:
        f = await iniciada(fuente(gestor, reloj))
        reloj.avanzar(301)
        return await asyncio.gather(*(f.obtener("github_token") for _ in range(20)))

    valores = correr(paso)
    assert {valor(v) for v in valores} == {VALOR_GITHUB}
    assert gestor.lecturas["github_token"] == 2  # la del inicio y una sola relectura


# --- AppRole y renovación ----------------------------------------------------------------------


def test_spec0011_secret_id_invalido_espera_creciente_hasta_60_s() -> None:
    gestor = GestorFalso()

    async def paso() -> tuple[list[float], FuenteVault]:
        f = fuente(gestor, secret_id="otro-secret-id-que-no-sirve")
        return [await f.ciclo() for _ in range(9)], f

    esperas, f = correr(paso)
    assert esperas == [1, 2, 4, 8, 16, 32, 60, 60, 60]
    assert esperas[-1] == ESPERA_LOGIN_MAX_S
    assert f.nombres() == frozenset()
    assert f.estado().error == SIN_ACCESO


def test_spec0011_e7_gestor_caido_al_arrancar_y_luego_vuelve() -> None:
    gestor, reloj = GestorFalso(), Reloj()
    gestor.caido = True

    async def paso() -> tuple[frozenset[str], frozenset[str]]:
        f = fuente(gestor, reloj)
        await f.ciclo()
        sin = f.nombres()
        gestor.caido = False
        reloj.avanzar(5)
        await f.ciclo()
        return sin, f.nombres()

    sin, con = correr(paso)
    assert sin == frozenset()
    assert con == {"github_token", "eco_key"}


def test_spec0011_renueva_a_los_dos_tercios_de_la_vida() -> None:
    gestor, reloj = GestorFalso(vida_s=900), Reloj()

    async def paso() -> tuple[float, float]:
        f = fuente(gestor, reloj)
        primera = await f.ciclo()
        reloj.avanzar(600)
        segunda = await f.ciclo()
        return primera, segunda

    primera, segunda = correr(paso)
    assert primera == 600  # 2/3 de 900
    assert segunda == 600
    assert gestor.renovaciones == 1 and gestor.logins == 1


def test_spec0011_token_no_renovable_vuelve_a_entrar() -> None:
    gestor, reloj = GestorFalso(vida_s=900, renovable=False), Reloj()

    async def paso() -> None:
        f = fuente(gestor, reloj)
        await f.ciclo()
        reloj.avanzar(600)
        assert await f.ciclo() == 0  # suelta el token
        await f.ciclo()  # y entra de nuevo

    correr(paso)
    assert gestor.renovaciones == 0 and gestor.logins == 2


def test_spec0011_403_al_leer_fuerza_un_login_nuevo() -> None:
    gestor, reloj = GestorFalso(), Reloj()

    async def paso() -> str | None:
        f = await iniciada(fuente(gestor, reloj))
        gestor.revocar()
        reloj.avanzar(301)
        assert await f.obtener("github_token") is None  # D-03: sin valor vencido
        reloj.avanzar(5)
        await f.ciclo()  # la tarea de fondo despertada vuelve a entrar y relee
        return valor(await f.obtener("github_token"))

    assert correr(paso) == VALOR_GITHUB
    assert gestor.logins == 2


def test_spec0011_faltantes_se_reintentan_cada_30_s_como_maximo() -> None:
    gestor = GestorFalso()
    gestor.kv.pop("github_token")
    f = fuente(gestor)
    assert correr(f.ciclo) == REINTENTO_FALTANTES_S


def test_spec0011_iniciar_y_cerrar_con_la_tarea_de_fondo() -> None:
    gestor = GestorFalso()

    async def paso() -> frozenset[str]:
        f = fuente(gestor)
        await f.iniciar()
        nombres = f.nombres()
        await f.cerrar()
        return nombres

    assert correr(paso) == {"github_token", "eco_key"}


def test_spec0011_la_tarea_de_fondo_vuelve_a_entrar_tras_un_403() -> None:
    gestor = GestorFalso()

    async def paso() -> int:
        f = fuente(gestor, Reloj(), ttl_s=10)
        await f.iniciar()
        gestor.revocar()
        f._entradas["github_token"].leido_en = 0  # caché vencida sin mover el reloj
        await f.obtener("github_token")  # 403: despierta a la tarea
        for _ in range(50):
            await asyncio.sleep(0)
            if gestor.logins == 2:
                break
        await f.cerrar()
        return gestor.logins

    assert correr(paso) == 2


# --- Credenciales -------------------------------------------------------------------------------


def test_spec0011_e2_credenciales_se_retiran_del_entorno() -> None:
    entorno = {"AGENTGUARD_VAULT_ROLE_ID": ROLE_ID, "AGENTGUARD_VAULT_SECRET_ID": SECRET_ID}
    role_id, secret_id = leer_credenciales(entorno)
    assert entorno == {}
    assert role_id.get_secret_value() == ROLE_ID and secret_id.get_secret_value() == SECRET_ID


@pytest.mark.parametrize(
    "entorno",
    [
        {"AGENTGUARD_VAULT_ROLE_ID": ROLE_ID},
        {"AGENTGUARD_VAULT_ROLE_ID": "", "AGENTGUARD_VAULT_SECRET_ID": SECRET_ID},
        {"AGENTGUARD_VAULT_ROLE_ID": "a\nb", "AGENTGUARD_VAULT_SECRET_ID": SECRET_ID},
        {"AGENTGUARD_VAULT_ROLE_ID": ROLE_ID, "AGENTGUARD_VAULT_SECRET_ID": "x" * 513},
    ],
)
def test_spec0011_credenciales_invalidas_sin_valores(entorno: dict[str, str]) -> None:
    copia = dict(entorno)
    with pytest.raises(ConfiguracionVaultInvalida) as error:
        leer_credenciales(entorno)
    assert entorno == {}  # las dos se retiran aunque una sea inválida
    assert all(v not in str(error.value) for v in copia.values() if v)


def test_spec0011_arranque_las_trata_como_sensibles() -> None:
    from app.arranque import es_sensible

    assert es_sensible("AGENTGUARD_VAULT_ROLE_ID")
    assert es_sensible("AGENTGUARD_VAULT_SECRET_ID")


# --- E4: nada sale -----------------------------------------------------------------------------


def test_spec0011_e4_ni_repr_ni_estado_ni_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    gestor, reloj = GestorFalso(), Reloj()

    async def paso() -> FuenteVault:
        f = await iniciada(
            fuente(gestor, reloj, rutas={"eco_key": {"ruta": "ruta/privada", "clave": "c"}})
        )
        gestor.caido = True
        reloj.avanzar(301)
        await f.obtener("github_token")
        gestor.caido = False
        gestor.revocar()
        reloj.avanzar(5)
        await f.obtener("github_token")
        return f

    f = correr(paso)
    # Los de httpx no cuentan: la app los deja en WARNING (configurar_logging), sin la URL.
    propios = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("agentguard"))
    salidas = [repr(f), f.estado().model_dump_json(), propios]
    prohibidos = [VALOR_GITHUB, VALOR_ECO, ROLE_ID, SECRET_ID, "token-falso-", "ruta/privada"]
    for salida in salidas:
        for prohibido in prohibidos:
            assert prohibido not in salida
