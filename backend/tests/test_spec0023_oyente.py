"""SPEC-0023 T2 y P-01: de una línea de log a un evento."""

import ast
import json
import logging
from pathlib import Path
from typing import Any

import pytest

from app.auditoria.modelos import MAX_TEXTO, Evento
from app.auditoria.oyente import evento_de
from app.auditoria.servicio import va_sola
from app.core.registro import AUDITADOS

APP = Path(__file__).resolve().parents[1] / "app"


def linea(logger: str, mensaje: str, **extra: Any) -> logging.LogRecord:
    registro = logging.LogRecord(logger, logging.INFO, __file__, 1, mensaje, None, None)
    registro.__dict__.update(extra)
    return registro


def de(logger: str, **datos: Any) -> Evento:
    evento = evento_de(linea(logger, json.dumps(datos, ensure_ascii=False)))
    assert evento is not None
    return evento


def test_spec0023_rf01_los_campos_de_cada_linea() -> None:
    evento = de(
        "agentguard.secretos.auditoria",
        agente="demo",
        accion="github.crear_issue",
        resultado="201",
        ms=12,
    )
    assert (evento.parte, evento.resultado, evento.agente) == ("secretos", "201", "demo")
    assert evento.destino == "github.crear_issue" and evento.detalle == {"ms": 12}
    decision = de(
        "agentguard.aprobacion.auditoria",
        agente="demo",
        destino="web:eco.ejemplo",
        resultado="negada",
        solicitud="abcd1234",
        por="ana",
        opinion=["destructiva"],
    )
    assert (decision.persona, decision.solicitud) == ("ana", "abcd1234")
    assert decision.detalle == {"opinion": ["destructiva"]}
    sesion = de("agentguard.mcp.auditoria", agente="demo", sesion="1a2b3c4d…", resultado="ok")
    assert sesion.sesion == "1a2b3c4d…"


def test_spec0023_e1_identidad_trae_los_datos_aparte_del_texto() -> None:
    registro = linea(
        "agentguard.identidad",
        "identidad usuario=ana resultado=ingreso",
        auditoria={"resultado": "ingreso", "persona": "ana"},
    )
    evento = evento_de(registro)
    assert evento is not None
    assert (evento.parte, evento.persona, evento.resultado) == ("identidad", "ana", "ingreso")
    assert evento_de(linea("agentguard.identidad", "otro aviso de identidad")) is None


@pytest.mark.parametrize(
    "registro",
    [
        linea("agentguard.broker.auditoria", '{"resultado": "201"}'),  # el broker no entra (P-3)
        linea("agentguard.auditoria_bd", '{"resultado": "x"}'),
        linea("agentguard.secretos.auditoria", "no es JSON"),
        linea("agentguard.secretos.auditoria", "[1, 2]"),
        linea("agentguard.secretos.auditoria", '{"agente": "demo"}'),  # sin resultado
    ],
    ids=["broker", "historial", "texto", "lista", "sin-resultado"],
)
def test_spec0023_lo_que_no_es_un_evento_no_lanza(registro: logging.LogRecord) -> None:
    assert evento_de(registro) is None


def test_spec0023_rf02_lo_del_agente_se_recorta_y_se_sanea() -> None:
    hostil = "a\u202eb\x00c\u2028d\ne<script>" + "x" * 5000
    evento = de(
        "agentguard.secretos.auditoria",
        agente="demo",
        accion=hostil,
        resultado="403",
        herramienta=hostil,
    )
    assert evento.destino is not None and len(evento.destino) == MAX_TEXTO
    assert evento.destino.startswith("abcde<script>")  # el HTML es texto: lo escapa la pantalla
    assert evento.detalle["herramienta"] == evento.destino
    enorme = de("agentguard.egresos.auditoria", resultado="403", reglas=["r" * 200] * 50)
    assert enorme.detalle == {"recortado": True}


def test_spec0023_rf06_que_va_solo_y_que_se_agrupa() -> None:
    secretos = "agentguard.secretos.auditoria"
    assert va_sola(de(secretos, agente="demo", resultado="201", ms=3))
    assert va_sola(de("agentguard.aprobacion.auditoria", resultado="negada", solicitud="a1"))
    assert not va_sola(de(secretos, agente="demo", resultado="429"))
    for resultado, sola in (("ingreso", True), ("ingreso-fallido", False)):
        registro = linea("agentguard.identidad", "x", auditoria={"resultado": resultado})
        evento = evento_de(registro)
        assert evento is not None and va_sola(evento) is sola


def test_spec0023_todo_logger_de_auditoria_esta_en_la_lista() -> None:
    """P-01: quien agregue un logger de auditoría tiene que sumarlo, o quedaría fuera del
    historial sin que nada lo diga."""
    encontrados = set()
    for archivo in APP.rglob("*.py"):
        if archivo.relative_to(APP).parts[0] == "broker":
            continue  # su log se queda en su proceso (P-3)
        for nodo in ast.walk(ast.parse(archivo.read_text(encoding="utf-8"))):
            if (
                isinstance(nodo, ast.Call)
                and getattr(nodo.func, "attr", None) == "getLogger"
                and nodo.args
                and isinstance(nodo.args[0], ast.Constant)
                and str(nodo.args[0].value).endswith(".auditoria")
            ):
                encontrados.add(nodo.args[0].value)
    assert encontrados and encontrados <= set(AUDITADOS)
