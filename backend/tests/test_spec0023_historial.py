"""SPEC-0023 T3: agrupar, horas, topes, guardar, purgar y el ciclo de vida."""

import logging
from datetime import timedelta

import pytest

from app.auditoria import servicio as modulo
from tests.auditoria_util import INICIO, ejecucion, nuevo_historial, rechazo


async def test_spec0023_rf06_la_primera_al_momento_y_las_demas_contadas_con_su_hora() -> None:
    historial, almacen, reloj = nuevo_historial()
    for _ in range(3):
        historial.anotar(rechazo(reloj))
        reloj.avanzar(1.5)
    await historial.vaciar()
    [primera] = almacen.filas
    assert (primera.veces, primera.cuando) == (1, INICIO)

    reloj.avanzar(60)
    historial.cerrar_ventanas()
    await historial.vaciar()
    [_, resto] = almacen.filas
    assert resto.veces == 2 and resto.desde == INICIO + timedelta(seconds=1.5)
    assert resto.cuando == INICIO + timedelta(seconds=3)
    assert resto.horas() == [INICIO + timedelta(seconds=1.5), INICIO + timedelta(seconds=3)]


async def test_spec0023_rf06_lo_distinto_no_se_junta_y_las_ejecuciones_van_solas() -> None:
    historial, almacen, reloj = nuevo_historial()
    for cambios in ({}, {"agente": "otro"}, {"destino": "eco.query"}, {"resultado": "403"}):
        historial.anotar(rechazo(reloj, **cambios))
    for _ in range(3):
        historial.anotar(ejecucion(reloj))
    await historial.vaciar()
    assert [e.veces for e in almacen.filas] == [1] * 7


async def test_spec0023_rf06_pasada_la_ventana_vuelve_a_empezar() -> None:
    historial, almacen, reloj = nuevo_historial()
    historial.anotar(rechazo(reloj))
    reloj.avanzar(61)
    historial.anotar(rechazo(reloj))  # otra ventana: es la primera otra vez
    await historial.vaciar()
    assert [e.veces for e in almacen.filas] == [1, 1]


async def test_spec0023_ce7_una_avalancha_no_oculta_lo_que_se_ejecuta(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(modulo, "COLA", 150)
    historial, almacen, reloj = nuevo_historial()
    for i in range(5000):  # destino distinto cada vez, para que no se agrupen
        historial.anotar(rechazo(reloj, resultado="403", destino=f"inventada.{i}"))
    historial.anotar(ejecucion(reloj))
    historial.cerrar_ventanas(todas=True)
    await historial.vaciar()

    assert [e for e in almacen.filas if "ms" in e.detalle]  # quedó
    assert historial.no_guardados == 0
    otros = [e for e in almacen.filas if e.destino == "(otros)"]
    assert [e.veces for e in otros] == [5000 - modulo.MAX_CLAVES]  # contado, no perdido
    assert sum(e.veces for e in almacen.filas if e.resultado == "403") == 5000


async def test_spec0023_rf06_pasado_el_maximo_de_horas_queda_el_contador(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(modulo, "MAX_HORAS", 3)
    historial, almacen, reloj = nuevo_historial()
    for _ in range(11):
        historial.anotar(rechazo(reloj))
        reloj.avanzar(1)
    historial.cerrar_ventanas(todas=True)
    await historial.vaciar()
    resto = almacen.filas[-1]
    assert resto.veces == 10 and len(resto.horas()) == 3
    assert (resto.desde, resto.cuando) == (
        INICIO + timedelta(seconds=1),
        INICIO + timedelta(seconds=10),
    )


async def test_spec0023_p1_con_la_base_caida_se_cuenta_y_luego_vuelve(
    caplog: pytest.LogCaptureFixture,
) -> None:
    historial, almacen, reloj = nuevo_historial()
    almacen.caida = True
    for _ in range(2):
        historial.anotar(ejecucion(reloj))
        await historial.vaciar()
    assert historial.estado() == {"guardando": False, "no_guardados": 2, "retencion_dias": 90}
    assert caplog.text.count("No se pudo guardar la auditoría") == 1  # una vez, no en cada lote

    almacen.caida = False
    historial.anotar(ejecucion(reloj))
    await historial.vaciar()
    assert historial.guardando and len(almacen.filas) == 1


async def test_spec0023_p03_con_la_cola_llena_se_cuenta(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(modulo, "COLA", 2)
    historial, almacen, reloj = nuevo_historial()
    for _ in range(5):
        historial.anotar(ejecucion(reloj))
    await historial.vaciar()
    assert (len(almacen.filas), historial.no_guardados) == (2, 3)


async def test_spec0023_rf05_la_purga_borra_solo_lo_vencido(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(modulo, "TANDA", 2)  # en varias tandas
    historial, almacen, reloj = nuevo_historial()
    for _ in range(5):
        historial.anotar(ejecucion(reloj, cuando=INICIO - timedelta(days=91)))
    historial.anotar(ejecucion(reloj, cuando=INICIO - timedelta(days=89)))
    await historial.vaciar()
    await historial.purgar()
    assert [e.cuando for e in almacen.filas] == [INICIO - timedelta(days=89)]


async def test_spec0023_arrancar_escucha_los_logs_y_cerrar_guarda_lo_pendiente() -> None:
    historial, almacen, _ = nuevo_historial()
    auditoria = logging.getLogger("agentguard.secretos.auditoria")
    antes = list(auditoria.handlers)
    auditoria.setLevel(logging.INFO)
    await historial.arrancar()
    for _ in range(2):
        auditoria.info('{"agente": "demo", "accion": "x", "resultado": "429"}')
    await historial.cerrar()  # sin esperar la ventana
    assert [e.veces for e in almacen.filas] == [1, 1]
    assert auditoria.handlers == antes
    auditoria.info('{"agente": "demo", "accion": "x", "resultado": "429"}')
    await historial.vaciar()
    assert len(almacen.filas) == 2
    auditoria.setLevel(logging.NOTSET)
