"""SPEC-0022 T2: la opinión en la solicitud. Sin base: AlmacenMemoria."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from app.aprobacion import Solicitud
from tests.dobles.aprobaciones import AlmacenMemoria

AHORA = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


def solicitud(**cambios: Any) -> Solicitud:
    base = Solicitud(
        id="s" * 32,
        agente="soporte",
        sesion=b"s" * 32,
        sesion_corta="abcdefgh…",
        destino="github.borrar_repo",
        metodo="DELETE",
        huella=b"h" * 32,
        motivo="siempre",
        origen=None,
        estado="pendiente",
        creada=AHORA,
        vence=AHORA + timedelta(minutes=15),
    )
    return replace(base, **cambios)


def test_spec0022_rf01_sin_pedirla_no_aparece_la_clave() -> None:
    assert "opinion" not in solicitud().para_aprobador()


def test_spec0022_e4_cada_estado() -> None:
    pedida = solicitud(opinion_pedida=True)
    assert pedida.para_aprobador()["opinion"] == {"estado": "sin_opinion", "marcas": []}
    en_curso = replace(pedida, opinion_en_curso=True)
    assert en_curso.para_aprobador()["opinion"]["estado"] == "consultando"
    assert replace(en_curso, estado="negada").para_aprobador()["opinion"]["estado"] == "sin_opinion"
    sin_marcas = replace(pedida, opinion_marcas=())
    assert sin_marcas.para_aprobador()["opinion"] == {"estado": "lista", "marcas": []}
    marcada = replace(en_curso, opinion_marcas=("destructiva",))
    assert marcada.para_aprobador()["opinion"] == {"estado": "lista", "marcas": ["destructiva"]}


def test_spec0022_rf04_el_agente_no_la_ve() -> None:
    marcada = solicitud(opinion_pedida=True, opinion_marcas=("dirige",))
    assert set(marcada.para_agente()) == {"id", "estado", "vence"}


async def test_spec0022_e7_solo_se_anota_en_una_pendiente() -> None:
    almacen = AlmacenMemoria()
    nueva, _ = await almacen.crear(solicitud(opinion_pedida=True), 5, 50, AHORA)
    assert await almacen.anotar_opinion(nueva.id, ("dirige",)) is True
    await almacen.decidir(nueva.id, "negada", None, "ana", AHORA, AHORA)
    assert await almacen.anotar_opinion(nueva.id, ("destructiva",)) is False
    assert almacen.filas[nueva.id].opinion_marcas == ("dirige",)
    assert await almacen.anotar_opinion("no-existe", ()) is False
