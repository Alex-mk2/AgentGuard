# SPEC-0018 — Tareas

> Spec: [spec.md](spec.md) · Plan: [plan.md](plan.md). Se marcan al terminarlas.

## El cliente del modelo (H2, H3; nada depende de otro módulo)
- [x] **T1** `opinion/cache.py` (LRU) y `opinion/fondo.py` (cola con prioridad, P-02 y P-03).
- [x] **T2** `opinion/config.py` (`tope_fondo_s`, `cache`, `calentar`) y `opinion/cliente.py`
  (caché, `*_en_cache`, `en_fondo`, `arrancar`, estado y cierre). Depende de T1.
- [x] **T3** `tests/opinion_util.py`, `test_spec0018_cache.py` y `test_spec0018_fondo.py`.
  Depende de T2.

## Inyección (H1; depende de T2)
- [x] **T4** `anotar` filtra por `huella` (`inyeccion/almacen.py`, `tests/dobles/sesiones.py`).
- [x] **T5** `inyeccion/contencion.py` (regla de espera, anotación tardía), `rutas.py`
  (`esperar=True`) y `main.py` (arrancar y cerrar antes que la base). Depende de T2 y T4.
- [x] **T6** `test_spec0018_inyeccion.py` (E1–E5, casos borde) y los cambios intencionales en
  `test_spec0013_inyeccion.py`. Depende de T5.

## Tríada (H2; depende de T2)
- [x] **T7** `triada/analisis.py` y `modelos.py` (`de_cache`), con sus pruebas (E9).

## Frontend, despliegue y documentación
- [x] **T8** `inyeccion.ts`, `triada.ts` y sus pruebas (E12).
- [x] **T9** `opinion.yml` (`OLLAMA_KEEP_ALIVE: -1`, E11) y revisar `verificar.sh`.
- [x] **T10** Enmienda en SPEC-0013, `context.md`, README, hoja de ruta y `PROGRESS.md`.

## Validación
- [x] **T11** Romper a propósito (sin prioridad, sin filtro de `huella`, guardar «sin opinión»),
  ver fallar las pruebas y revertir. **Resultado** (sobre una copia): las seis roturas hacen
  fallar pruebas: sin prioridad 1, sin `huella` 2, guardar «sin opinión» 4, nunca esperar 14,
  esperar siempre 8 y la caché gastando cupo 2.
- [x] **T12** Las 5 capas en local. **Resultado** (2026-12-12): ruff, mypy, bandit y pip-audit
  limpios; pytest 1735; integración 49; frontend 120, build y npm audit 0; Trivy 0;
  `verificar.sh` en verde con `aprobadores.yml` (sin `opinion.yml`, que es T13); gitleaks sin
  fugas en el historial ni en los archivos cambiados. Se sumó `test_spec0018_integracion.py`.
- [x] **T13** **Con Alex:** corrida manual (guía de validación del plan), junto con T18 de
  SPEC-0017. **Resultado** (`qwen3:4b-instruct` en CPU, red aislada, 2026-12-13), con un script
  dentro de `app` y una acción marcada `confiable` por un override temporal:

  | Medición | SPEC-0013 T17 | Ahora |
  |---|---|---|
  | Primera inspección tras arrancar | 25,7 s, sin opinión | 5,6 s, con opinión |
  | La misma inspección | 2,8 s | 0,01 s (caché) |
  | Lectura web | 2,4 s extra | 0,33 s en total, sin esperar |
  | Acción confiable en sesión limpia (espera) | — | 8,9 s con la red |
  | Tríada de 3 herramientas | ~12 s por herramienta | 44,4 s; repetida, 0,00 s y 0 consultas |

  La cancelación funciona: Ollama corta la consulta de fondo (`500` a los 307 ms), la que decide
  responde en 4,4 s y la de fondo se reintenta después; no hace falta `OLLAMA_NUM_PARALLEL`.
  0 consultas sin opinión. El calentamiento tardó 59 s en este equipo: una consulta que decida
  antes puede quedarse sin opinión y decide la regla sola. El modelo en caliente fue más lento
  que en T17 (4 a 8 s frente a 2,8 s), sin causa medida.

## Análisis
- **Ruta crítica:** T1 → T2 → T5 → T6 → T12.
- **En paralelo:** T7 con T4–T6; T8 y T9 apenas exista T5.
