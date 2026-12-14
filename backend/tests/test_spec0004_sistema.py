"""SPEC-0004, arquitectura: dependencias en un solo sentido (`secretos → egresos → agentes`) y
ningún módulo entra al interior de otro (context.md §2).

SPEC-0005 suma `inyeccion`: `secretos → {egresos, inyeccion}`, `egresos → inyeccion` e
`inyeccion → agentes` (RF-03).

SPEC-0006 suma `aprobacion`: `secretos` y `egresos` la llaman, y ella solo usa `agentes`, `base` e
`inyeccion` (RF-03). `inyeccion` no la conoce: le avisa por un callback al cerrar una sesión.

SPEC-0007 suma `mcp`: usa los módulos por su parte pública y ninguno lo importa (RF-01).

SPEC-0009 suma `identidad`: la usan las rutas de los módulos y ella no importa ninguno de dominio,
solo `base` y `core` (RF-04).

SPEC-0013 suma `opinion`: la usan `triada` e `inyeccion`, y ella no importa ningún módulo (P-01).

SPEC-0014 suma `firma`: la usan `aprobacion`, `secretos` y el broker, y ella no importa ningún
módulo (P-01). SPEC-0015 saca las passkeys del dashboard: `identidad → {base, firma}` pasa a
`identidad → {base}`.

SPEC-0016 suma `pki`: la usan `secretos` y el broker, y ella no importa ningún módulo (P-01).

SPEC-0017: `inyeccion` guarda las sesiones en Postgres, así que ahora usa `base` y `core`
(`inyeccion → {agentes, base, core, opinion}`); sigue sin importar ningún módulo de dominio."""

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
MODULOS = (
    "agentes",
    "aprobacion",
    "auditoria",
    "egresos",
    "firma",
    "identidad",
    "inyeccion",
    "mcp",
    "opinion",
    "pki",
    "secretos",
    "triada",
)


def _importados(archivo: Path) -> set[str]:
    importados: set[str] = set()
    for nodo in ast.walk(ast.parse(archivo.read_text(encoding="utf-8"))):
        if isinstance(nodo, ast.Import):
            importados |= {alias.name for alias in nodo.names}
        elif isinstance(nodo, ast.ImportFrom) and nodo.module:
            importados.add(nodo.module)
    return importados


def test_spec0004_dependencias_en_un_sentido() -> None:
    prohibido = {
        "agentes": {
            "aprobacion",
            "egresos",
            "firma",
            "identidad",
            "inyeccion",
            "mcp",
            "secretos",
            "triada",
        },
        "identidad": {
            "agentes",
            "aprobacion",
            "egresos",
            "firma",
            "inyeccion",
            "mcp",
            "secretos",
            "triada",
        },
        "aprobacion": {"egresos", "mcp", "secretos", "triada"},
        "egresos": {"mcp", "secretos", "triada"},
        "inyeccion": {"aprobacion", "egresos", "mcp", "secretos", "triada"},
        "mcp": {"triada"},
        "secretos": {"mcp", "triada"},
        "triada": {"agentes", "aprobacion", "egresos", "identidad", "inyeccion", "mcp", "secretos"},
        "opinion": set(MODULOS) - {"opinion"},
        "firma": set(MODULOS) - {"firma"},
        "pki": set(MODULOS) - {"pki"},
        "auditoria": set(MODULOS) - {"auditoria"},
    }
    infractores = []
    for modulo, vetados in prohibido.items():
        for archivo in (APP / modulo).rglob("*.py"):
            for importado in _importados(archivo):
                partes = importado.split(".")
                if partes[0] == "app" and len(partes) > 1 and partes[1] in vetados:
                    infractores.append(f"{archivo.relative_to(APP)} → {importado}")
    assert infractores == []


def test_spec0023_solo_quien_arma_la_app_conoce_el_historial() -> None:
    """Los módulos auditan con su log: ninguno importa `app.auditoria`, salvo la línea de comandos
    de identidad, que corre aparte y guarda sus cambios."""
    permitidos = {Path("main.py"), Path("identidad/__main__.py")}
    infractores = [
        str(archivo.relative_to(APP))
        for archivo in APP.rglob("*.py")
        if archivo.relative_to(APP).parts[0] != "auditoria"
        and archivo.relative_to(APP) not in permitidos
        and any(importado.startswith("app.auditoria") for importado in _importados(archivo))
    ]
    assert infractores == []


def test_spec0004_solo_lo_publico_de_otro_modulo() -> None:
    """Desde otro módulo (o `main`) se importa `app.<modulo>`, nunca `app.<modulo>.<interior>`."""
    infractores = []
    for archivo in APP.rglob("*.py"):
        propio = archivo.relative_to(APP).parts[0]
        for importado in _importados(archivo):
            partes = importado.split(".")
            if (
                partes[0] == "app"
                and len(partes) > 2
                and partes[1] in MODULOS
                and partes[1] != propio
            ):
                infractores.append(f"{archivo.relative_to(APP)} → {importado}")
    assert infractores == []
