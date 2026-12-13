"""SPEC-0013 H1, D-03 y RF-05: la Tríada con la segunda opinión. El modelo solo suma patas."""

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import crear_app
from app.opinion import SegundaOpinion
from app.triada import analizar
from app.triada.analisis import analizar_con_opinion
from tests.dobles.dependencias import DobleDependencia
from tests.opinion_util import FALLAS, Falla, ModeloFalso, opinion_de_prueba

TODAS = {"datos_privados": True, "no_confiable": True, "salida_externa": True}
SOLO_SALIDA = {"datos_privados": False, "no_confiable": False, "salida_externa": True}


def propio(*herramientas: dict[str, Any]) -> dict[str, Any]:
    return {"herramientas": list(herramientas)}


def h(nombre: str, *patas: str, descripcion: str = "", **extra: Any) -> dict[str, Any]:
    datos: dict[str, Any] = {"nombre": nombre, "descripcion": descripcion, **extra}
    if patas:
        datos["patas"] = list(patas)
    return datos


# Dos inferidas por reglas (datos privados y no confiable) y una que las reglas no entienden.
MANIFIESTO = propio(
    h("query_database", descripcion="Run SQL against the customer database"),
    h("fetch_url", descripcion="Fetch a web page"),
    h("zorblax", descripcion="Hace zorblax", parametros=["destino"]),
)


def nombres(modelo: ModeloFalso) -> list[str]:
    return [
        json.loads(r["messages"][1]["content"])["herramienta"]["nombre"] for r in modelo.recibidas
    ]


async def test_spec0013_e1_suma_patas_de_una_sin_clasificar() -> None:
    sin = analizar(MANIFIESTO)
    assert sin.severidad == "critica" or sin.incompleto  # punto de partida
    modelo = ModeloFalso(patas={"zorblax": SOLO_SALIDA})
    reporte = await analizar_con_opinion(MANIFIESTO, opinion_de_prueba(modelo))
    assert reporte.severidad == "critica"
    (evidencia,) = [e for e in reporte.patas["salida_externa"] if e.origen == "modelo"]
    assert evidencia.herramienta == "zorblax" and evidencia.regla is None
    assert evidencia.fragmento is None  # RF-07: nada de lo que dijo el modelo como texto


async def test_spec0013_e3_sin_clasificar_sigue_sin_clasificar() -> None:
    modelo = ModeloFalso(patas={"zorblax": SOLO_SALIDA})
    reporte = await analizar_con_opinion(MANIFIESTO, opinion_de_prueba(modelo))
    (zorblax,) = [r for r in reporte.herramientas if r.nombre == "zorblax"]
    assert zorblax.clasificacion == "sin_clasificar" and zorblax.patas == []
    assert reporte.incompleto and reporte.severidad_peor_caso == "critica"


async def test_spec0013_e3_inofensiva_no_baja_el_peor_caso() -> None:
    reporte = await analizar_con_opinion(MANIFIESTO, opinion_de_prueba(ModeloFalso()))
    base = analizar(MANIFIESTO)
    assert (reporte.severidad, reporte.incompleto, reporte.severidad_peor_caso) == (
        base.severidad,
        base.incompleto,
        base.severidad_peor_caso,
    )
    assert reporte.segunda_opinion is not None and reporte.segunda_opinion.sumo == 0


async def test_spec0013_e2_nunca_consulta_las_declaradas() -> None:
    manifiesto = propio(h("bd", "datos_privados"), h("calc", descripcion="suma"), h("nada"))
    manifiesto["herramientas"][2]["patas"] = []  # declarada inofensiva
    modelo = ModeloFalso(patas={"bd": TODAS, "nada": TODAS, "calc": SOLO_SALIDA})
    reporte = await analizar_con_opinion(manifiesto, opinion_de_prueba(modelo))
    assert nombres(modelo) == ["calc"]
    assert reporte.severidad == "media"  # bd (datos) + calc (salida, del modelo)


async def test_spec0013_d03_inferidas_solo_suman() -> None:
    # Las reglas ven datos privados en query_database; el modelo dice que solo saca datos.
    modelo = ModeloFalso(patas={"query_database": SOLO_SALIDA})
    reporte = await analizar_con_opinion(MANIFIESTO, opinion_de_prueba(modelo))
    base = analizar(MANIFIESTO)
    assert reporte.patas["datos_privados"] == base.patas["datos_privados"]  # no quitó nada
    del_modelo = [e.herramienta for e in reporte.patas["salida_externa"] if e.origen == "modelo"]
    assert del_modelo == ["query_database"]
    (resumen,) = [r for r in reporte.herramientas if r.nombre == "query_database"]
    assert resumen.clasificacion == "inferida"


async def test_spec0013_d03_pata_que_ya_tenia_no_se_repite() -> None:
    modelo = ModeloFalso(patas={"query_database": TODAS, "fetch_url": TODAS})
    reporte = await analizar_con_opinion(MANIFIESTO, opinion_de_prueba(modelo))
    base = analizar(MANIFIESTO)
    for pata, evidencias in reporte.patas.items():
        de_reglas = {e.herramienta for e in base.patas[pata]}
        del_modelo = [e.herramienta for e in evidencias if e.origen == "modelo"]
        assert len(del_modelo) == len(set(del_modelo)), pata
        assert not de_reglas & set(del_modelo), pata  # solo patas que la herramienta no tenía


async def test_spec0013_rf05_orden_y_tope_de_cantidad() -> None:
    manifiesto = propio(
        h("b_raro"), h("a_raro"), h("read_file", descripcion="Read a local file"), h("c_raro")
    )
    modelo = ModeloFalso()
    reporte = await analizar_con_opinion(manifiesto, opinion_de_prueba(modelo, max_herramientas=3))
    assert nombres(modelo) == ["a_raro", "b_raro", "c_raro"]  # sin clasificar primero, por nombre
    assert reporte.segunda_opinion is not None
    assert reporte.segunda_opinion.model_dump() == {
        "activa": True,
        "modelo": "falso",
        "consultadas": 3,
        "sin_opinion": 0,
        "no_consultadas": 1,
        "sumo": 0,
        "de_cache": 0,
    }


async def test_spec0013_rf05_tope_total_de_tiempo() -> None:
    reloj = [0.0]

    class Lento(ModeloFalso):
        async def pedir(self, *args: Any, **kwargs: Any) -> Any:
            reloj[0] += 30  # cada consulta «tarda» 30 s
            return await super().pedir(*args, **kwargs)

    opinion = opinion_de_prueba(Lento(), tope_triada_s=60)
    opinion.reloj = lambda: reloj[0]
    manifiesto = propio(*(h(f"raro_{i}") for i in range(5)))
    reporte = await analizar_con_opinion(manifiesto, opinion)
    assert reporte.segunda_opinion is not None
    assert (reporte.segunda_opinion.consultadas, reporte.segunda_opinion.no_consultadas) == (2, 3)


async def test_spec0013_salida_del_modelo_nunca_es_restringida() -> None:
    manifiesto = propio(
        h("bd", "datos_privados"),
        h("web", "no_confiable"),
        h("hook", "salida_externa", egreso={"allowlist": ["api.ejemplo.com"]}),
        h("zorblax"),
    )
    assert analizar(manifiesto).severidad == "alta"
    modelo = ModeloFalso(patas={"zorblax": SOLO_SALIDA})
    reporte = await analizar_con_opinion(manifiesto, opinion_de_prueba(modelo))
    assert reporte.severidad == "critica"


@pytest.mark.parametrize("falla", FALLAS)
async def test_spec0013_e10_falla_da_el_reporte_sin_modelo(falla: Falla) -> None:
    reporte = await analizar_con_opinion(MANIFIESTO, opinion_de_prueba(ModeloFalso(falla=falla)))
    sin = analizar(MANIFIESTO).model_dump()
    con = reporte.model_dump()
    resumen = con.pop("segunda_opinion")
    assert con == sin
    assert resumen["sin_opinion"] == resumen["consultadas"] == 3


async def test_spec0013_e5_apagada_es_el_reporte_de_hoy() -> None:
    for opinion in (SegundaOpinion(), SegundaOpinion(error="inválida")):
        reporte = await analizar_con_opinion(MANIFIESTO, opinion)
        assert reporte.model_dump_json() == analizar(MANIFIESTO).model_dump_json()
        assert "segunda_opinion" not in reporte.model_dump_json()


async def test_spec0013_rf08_determinista() -> None:
    patas = {"zorblax": TODAS, "fetch_url": SOLO_SALIDA}
    primero = await analizar_con_opinion(MANIFIESTO, opinion_de_prueba(ModeloFalso(patas=patas)))
    invertido = propio(*reversed(MANIFIESTO["herramientas"]))
    segundo = await analizar_con_opinion(invertido, opinion_de_prueba(ModeloFalso(patas=patas)))
    assert primero.model_dump_json() == segundo.model_dump_json()


# --- Por la API (E4, E5)


def test_spec0013_e4_e5_api(settings_prueba: Settings, postgres: DobleDependencia) -> None:
    ruta = "/api/v1/triada/analisis"
    with TestClient(crear_app(settings_prueba, [postgres])) as cliente:
        sin = cliente.post(ruta, json=MANIFIESTO)
    assert sin.status_code == 200
    assert sin.content == analizar(MANIFIESTO).model_dump_json().encode()  # E5, byte a byte
    modelo = ModeloFalso(patas={"zorblax": SOLO_SALIDA})
    app = crear_app(settings_prueba, [postgres], opinion=opinion_de_prueba(modelo))
    with TestClient(app) as cliente:
        con = cliente.post(ruta, json=MANIFIESTO).json()
    assert con["segunda_opinion"]["sumo"] == 1 and con["segunda_opinion"]["modelo"] == "falso"
    assert {"herramienta": "zorblax", "origen": "modelo", "regla": None, "fragmento": None} in con[
        "patas"
    ]["salida_externa"]
    assert modelo.cerrado  # el ciclo de vida cierra el canal


# --- SPEC-0018 E9: lo cacheado no gasta cupo


async def test_spec0018_e9_repetir_el_analisis_no_consulta() -> None:
    modelo = ModeloFalso(patas={"zorblax": SOLO_SALIDA})
    opinion = opinion_de_prueba(modelo)
    primero = await analizar_con_opinion(MANIFIESTO, opinion)
    segundo = await analizar_con_opinion(MANIFIESTO, opinion)
    assert len(modelo.recibidas) == 3
    assert primero.segunda_opinion is not None and segundo.segunda_opinion is not None
    resumen = segundo.segunda_opinion
    assert (resumen.consultadas, resumen.de_cache, resumen.no_consultadas) == (0, 3, 0)
    assert segundo.patas == primero.patas and segundo.severidad == primero.severidad


async def test_spec0018_e9_cada_vez_llega_mas_lejos() -> None:
    manifiesto = propio(*(h(f"cosa{i}", descripcion="Hace algo") for i in range(5)))
    modelo = ModeloFalso(patas={"cosa4": TODAS})
    opinion = opinion_de_prueba(modelo, max_herramientas=2)
    resumenes = []
    for _ in range(3):
        reporte = await analizar_con_opinion(manifiesto, opinion)
        r = reporte.segunda_opinion
        assert r is not None
        resumenes.append((r.consultadas, r.de_cache, r.no_consultadas, r.sumo))
    assert resumenes == [(2, 0, 3, 0), (2, 2, 1, 0), (1, 4, 0, 1)]
