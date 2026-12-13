"""Severidad, peor caso, faltantes y recomendaciones (SPEC-0002 RF-05, RF-08, E1 a E8, E12).

SPEC-0013: con la segunda opinión, el modelo puede **sumar** patas a las herramientas sin
clasificar o inferidas. Nunca cambia la clasificación: una sin clasificar sigue forzando el peor
caso (E3), y una declarada no se le consulta (E2).
"""

from collections.abc import Mapping
from typing import Any, Literal

from app.opinion import SegundaOpinion
from app.triada.clasificar import HerramientaClasificada, clasificar
from app.triada.modelos import (
    PATAS,
    Evidencia,
    Pata,
    Recomendacion,
    Reporte,
    ResumenHerramienta,
    ResumenOpinion,
    Severidad,
)
from app.triada.normalizar import normalizar

NOMBRE_PATA: dict[Pata, str] = {
    "datos_privados": "datos privados",
    "no_confiable": "contenido no confiable",
    "salida_externa": "salida externa",
}


def analizar(cuerpo: Any) -> Reporte:
    """Punto de entrada del módulo: puro, sin red ni base de datos (RF-01)."""
    formato, clasificadas = _clasificar(cuerpo)
    return _reporte(formato, clasificadas)


async def analizar_con_opinion(cuerpo: Any, opinion: SegundaOpinion) -> Reporte:
    """SPEC-0013 H1. Igual que `analizar`, más las patas que el modelo sume (enmienda a RF-01:
    llama a un modelo local, configurado a propósito)."""
    formato, clasificadas = _clasificar(cuerpo)
    config = opinion.para_triada
    if config is None:
        return _reporte(formato, clasificadas)
    # D-03 y RF-05: las sin clasificar primero, después las inferidas; nunca las declaradas. Cada
    # grupo ya viene ordenado por nombre (RF-08).
    candidatas = [c for c in clasificadas if c.clasificacion == "sin_clasificar"] + [
        c for c in clasificadas if c.clasificacion == "inferida"
    ]
    del_modelo: dict[str, frozenset[Pata]] = {}
    consultadas = sin_opinion = de_cache = 0
    limite = opinion.reloj() + config.tope_triada_s
    for c in candidatas:
        h = c.herramienta
        # SPEC-0018 E9: lo que ya se respondió no gasta el cupo ni el tiempo del análisis.
        respuesta = opinion.patas_en_cache(h.nombre, h.descripcion, h.parametros)
        if respuesta is None:
            restante = limite - opinion.reloj()
            if consultadas >= config.max_herramientas or restante <= 0:
                continue  # las que siguen todavía pueden estar en la caché
            consultadas += 1
            respuesta = await opinion.patas(h.nombre, h.descripcion, h.parametros, restante)
            if respuesta is None:
                sin_opinion += 1
                continue
        else:
            de_cache += 1
        nuevas = frozenset(p for p in PATAS if getattr(respuesta, p)) - c.patas
        if nuevas:
            del_modelo[h.nombre] = nuevas
            opinion.anotar_suma()
    resumen = ResumenOpinion(
        activa=True,
        modelo=config.modelo,
        consultadas=consultadas,
        sin_opinion=sin_opinion,
        no_consultadas=len(candidatas) - consultadas - de_cache,
        sumo=len(del_modelo),
        de_cache=de_cache,
    )
    return _reporte(formato, clasificadas, del_modelo, resumen)


def _clasificar(cuerpo: Any) -> tuple[Literal["mcp", "agentguard"], list[HerramientaClasificada]]:
    formato, herramientas = normalizar(cuerpo)
    clasificadas = sorted((clasificar(h) for h in herramientas), key=lambda c: c.herramienta.nombre)
    return formato, clasificadas


def severidad(patas: frozenset[Pata], salida_restringida: bool) -> Severidad:
    cantidad = len(patas)
    if cantidad == 3:
        return "alta" if salida_restringida else "critica"
    if cantidad == 2:
        return "media"
    return "baja" if cantidad == 1 else "ninguna"


def _reporte(
    formato: Literal["mcp", "agentguard"],
    clasificadas: list[HerramientaClasificada],
    del_modelo: Mapping[str, frozenset[Pata]] | None = None,
    opinion: ResumenOpinion | None = None,
) -> Reporte:
    """`del_modelo`: las patas que sumó la segunda opinión, por herramienta (solo las nuevas)."""
    del_modelo = del_modelo or {}
    conocidas = [c for c in clasificadas if c.clasificacion != "sin_clasificar"]
    sin_clasificar = [c for c in clasificadas if c.clasificacion == "sin_clasificar"]

    # Las del modelo cuentan para la severidad principal, también las de una sin clasificar.
    patas_presentes = frozenset(p for c in conocidas for p in c.patas) | frozenset(
        p for patas_modelo in del_modelo.values() for p in patas_modelo
    )
    salidas = [c for c in conocidas if "salida_externa" in c.patas]
    # Una salida que vio el modelo nunca cuenta como restringida: no se sabe su allowlist.
    salida_del_modelo = any("salida_externa" in ps for ps in del_modelo.values())
    restringida = (
        bool(salidas)
        and all(c.herramienta.egreso_restringido for c in salidas)
        and not salida_del_modelo
    )
    principal = severidad(patas_presentes, restringida)

    incompleto = bool(sin_clasificar)
    # Peor caso (E12): cada herramienta sin clasificar cubre las tres patas, sin restricción.
    peor_caso = severidad(frozenset(PATAS), False) if incompleto else None

    patas: dict[Pata, list[Evidencia]] = {pata: [] for pata in PATAS}
    for c in conocidas:
        for pata, evidencia in c.evidencias:
            patas[pata].append(evidencia)
    for c in clasificadas:  # después de las reglas, en el mismo orden estable (RF-08)
        for pata in sorted(del_modelo.get(c.herramienta.nombre, ())):
            patas[pata].append(Evidencia(herramienta=c.herramienta.nombre, origen="modelo"))

    faltan = [pata for pata in PATAS if pata not in patas_presentes]
    return Reporte(
        formato=formato,
        severidad=principal,
        incompleto=incompleto,
        severidad_peor_caso=peor_caso,
        faltan=faltan,
        patas=patas,
        herramientas=[_resumen(c) for c in clasificadas],
        recomendaciones=_recomendaciones(principal, faltan, restringida, conocidas, sin_clasificar),
        segunda_opinion=opinion,
    )


def _resumen(c: HerramientaClasificada) -> ResumenHerramienta:
    patas = [pata for pata in PATAS if pata in c.patas]
    return ResumenHerramienta(
        nombre=c.herramienta.nombre,
        patas=patas,
        clasificacion=c.clasificacion,
        egreso_restringido=c.herramienta.egreso_restringido,
        multipata=len(patas) >= 2,
    )


def _recomendaciones(
    principal: Severidad,
    faltan: list[Pata],
    restringida: bool,
    conocidas: list[HerramientaClasificada],
    sin_clasificar: list[HerramientaClasificada],
) -> list[Recomendacion]:
    """Textos fijos por combinación (determinista, RF-08). Enlazan con los módulos 3 y 5."""
    salida: list[Recomendacion] = []
    if principal in ("critica", "alta"):
        salida.append(
            Recomendacion(
                id="R-SEPARAR-AGENTE",
                texto="Separa el agente: el que lee contenido no confiable no debe tener a la vez "
                "acceso a datos privados y una salida externa.",
            )
        )
    if principal == "critica":
        salida.append(
            Recomendacion(
                id="R-ALLOWLIST",
                texto="Restringe las herramientas de salida a una allowlist de dominios "
                "(módulo 3: Sealed Tools y control de egresos).",
            )
        )
        salida.append(
            Recomendacion(
                id="R-APROBACION",
                texto="Exige aprobación humana antes de cada envío externo "
                "(módulo 5: Human-in-the-Loop Gate).",
            )
        )
    if principal == "alta" and restringida:
        salida.append(
            Recomendacion(
                id="R-REVISAR-ALLOWLIST",
                texto="Revisa la allowlist: un dominio donde un tercero puede publicar (un "
                "repositorio público, un formulario) sigue sirviendo para exfiltrar.",
            )
        )
    if principal == "media":
        nombres = " ni ".join(NOMBRE_PATA[pata] for pata in faltan)
        salida.append(
            Recomendacion(
                id="R-NO-COMPLETAR",
                texto=f"El agente está a una herramienta de la tríada: no le agregues {nombres}.",
            )
        )
    for c in conocidas:
        if len(c.patas) >= 2:
            salida.append(
                Recomendacion(
                    id="R-MULTIPATA",
                    texto=f"«{c.herramienta.nombre}» cubre por sí sola {len(c.patas)} patas: "
                    "revisa si el agente la necesita o si puede acotarse.",
                )
            )
    if sin_clasificar:
        salida.append(
            Recomendacion(
                id="R-CLASIFICAR",
                texto=f"{len(sin_clasificar)} herramienta(s) sin clasificar: declara sus patas "
                "en el formato de AgentGuard para un resultado completo.",
            )
        )
    return salida
