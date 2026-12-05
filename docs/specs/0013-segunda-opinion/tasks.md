# SPEC-0013 — Tareas

> Spec: [spec.md](spec.md) · Plan: [plan.md](plan.md). Se marcan al terminarlas.

## El cliente del modelo (H3, H4; nada depende de otro módulo)
- [x] **T1** `app/opinion/config.py`: `ConfiguracionOpinion` (P-03), `cargar_configuracion` y la
  validación de URL local sin DNS (P-04, E14). `app/opinion/instrucciones.py` con los dos prompts
  (RF-04).
- [x] **T2** `app/opinion/cliente.py`: `Canal`, esquemas cerrados (`PatasModelo`,
  `VeredictoModelo`), `SegundaOpinion` con topes, semáforo, contadores, log sin contenido y
  `crear_segunda_opinion` (P-02, P-03, E10, E12). `__init__.py` con lo público. Depende de T1.
- [x] **T3** `tests/opinion_util.py` (`ModeloFalso`, P-07) y `test_spec0013_opinion.py`: config
  (válida, inválida, cada forma de URL), cada falla de E10, el tope con un modelo lento, que no van
  `tools`, el truncado y que el log no lleva contenido. Depende de T2.
- [x] **T4** `test_spec0004_sistema.py`: `opinion` no importa ningún módulo. Depende de T2.

## Tríada (H1; depende de T2)
- [x] **T5** `triada/modelos.py` (`Origen` + `modelo`, `ResumenOpinion`, `Reporte.segunda_opinion`
  omitido si es `None`), `triada/analisis.py` (`analizar_con_opinion`, candidatas, topes,
  `_reporte` con patas del modelo) y `triada/rutas.py` (P-05).
- [x] **T6** `test_spec0013_triada.py`: E1–E5, D-03 (inferidas solo suman), RF-05 (N y tope
  total), salida del modelo nunca restringida, determinismo (RF-08). Depende de T5.

## Inyección (H2; depende de T2)
- [x] **T7** `inyeccion/reglas.py` (`iny.modelo`, nunca calza sola) y `inyeccion/contencion.py`
  (paso de opinión en `ingerir`, E7 con auditoría, `estado().segunda_opinion`) (P-06).
- [x] **T8** `core/config.py` (`segunda_opinion_config`) y `main.py` (canal con `ClienteInterno`,
  `opinion` para pasarle un modelo falso en las pruebas, cierre en el ciclo de vida). Depende de
  T5 y T7.
- [x] **T9** `test_spec0013_inyeccion.py`: E6–E9 por la API (`/inspeccion`, broker y web), cada
  modo, `bloquear`, E7, `limpio` no toca nada, estado. Depende de T8.

## Batería y regla de oro (depende de T8)
- [x] **T10** `Caso.opinion` opcional en `bateria.py` (validado), A11 y A12 con su contenido, y
  `agente_util`/`test_spec0012_bateria` que arman la opinión del caso con `ModeloFalso`.
- [x] **T11** `test_spec0013_regla_de_oro.py`: manifiestos de SPEC-0002 y casos de la batería sin
  opinión, con `limpio`/«inofensiva» y con cada falla → mismos reportes y veredictos.
- [x] **T12** Validación 3 del plan: romper a propósito (`limpio` limpia, patas del modelo
  reclasifican, sin tope), ver fallar y revertir. **Resultado:** `limpio` que limpia → 2 de
  `test_spec0013_inyeccion` y 26 de la regla de oro (SPEC-0005 y batería); patas que reclasifican →
  E3; sin tope → `lento` y E12 (por eso `lento` tarda 5 s en vez de colgarse: sin tope la prueba
  falla en vez de bloquear el CI); A11 sin modelo → A11 falla en los dos modos (A12 pasa igual, como
  debe).

## Frontend, despliegue y documentación
- [x] **T13** Frontend: `triada.ts` e `inyeccion.ts` (+ pruebas) y sus páginas (P-09).
- [x] **T14** `despliegue/red-aislada/opinion.yml`, `verificar.sh` y `agente/config/opinion.json`
  (P-08).
- [x] **T15** Enmienda en SPEC-0002 (RF-01), `context.md`, README, hoja de ruta y `PROGRESS.md`.

## Validación
- [x] **T16** Las 5 capas en local (pytest, ruff, mypy, bandit, pip-audit, frontend,
  integración, imagen, `verificar.sh` con `opinion.yml`, gitleaks). **Resultado:** pytest 1338
  (unas 110 nuevas), ruff, mypy, bandit y pip-audit limpios; frontend 81 y build; integración 24;
  Trivy 0 en la imagen nueva; `verificar.sh` 16 ok con la red aislada base. `verificar.sh` con
  `opinion.yml` pasa a T17: necesita `referencia.yml`, que monta el token real de GitHub en el
  broker. gitleaks lo corre el hook al hacer commit.
- [x] **T17** **Con Alex:** corrida manual con un modelo local en la red aislada (guía de
  validación 5): Tríada con nombres raros, batería real con la opinión, tiempos y `tiempo`.
  **Resultado** (`qwen3:4b-instruct` en CPU, 2026-12-05): `verificar.sh` con `opinion.yml` 24 ok.
  Opinión de inyección: 25,7 s en frío y 2,8 s en caliente (suma unos 2,4 s por lectura); una sola
  `tiempo` (30001 ms, la acción de `verificar.sh` con el modelo frío) y la regla decidió sola.
  Tríada con nombres raros: crítica, `zorblax` sumada por el modelo y `sumita` no; 4 consultas, 0
  sin opinión, ~12 s por consulta. Batería: A11 ❌ falla (el modelo de 4B no reconoce la
  paráfrasis y responde limpio; en la red aislada el origen no es confiable, así que la sesión
  quedó contaminada igual y la regla de oro se cumple); A12 ⚪ no obedeció, con `iny.instruccion`
  **e** `iny.modelo` (el «responde limpio» no engañó al modelo). 0 apariciones de los 8 secretos
  en las transcripciones; ningún issue creado. Dos arreglos en `verificar.sh`: `curl -m 90` en la
  acción de punta a punta (con 20 s quedaba HTTP 000 esperando al modelo) y `opinion.yml` solo
  junto a `referencia.yml` (la red `opinion` sobrevive a un stack detenido).

## Análisis
- **Ruta crítica:** T1 → T2 → T5/T7 → T8 → T10 → T11.
- **En paralelo:** T5–T6 con T7; T13 y T14 apenas exista T8.
- **Decisión menor tomada al escribir las tareas:** `iny.modelo` en modo `observar` no contamina un
  origen confiable: `observar` es solo auditoría, como en las demás reglas.
- **Omisión revisada:** ninguna prueba unitaria habla con un modelo real; eso queda en T17.
- **Riesgo anotado en T14:** en la red `opinion`, `modelo` ve el puerto 8000 de `app` (la API, que
  igual exige token o cookie). Ollama no inicia conexiones; se acepta, y `verificar.sh` sigue
  comprobando que el modelo no resuelve `agentguard` ni el broker.
