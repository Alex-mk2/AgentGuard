# SPEC-0024 — Tareas

> [Spec](spec.md) · [Plan](plan.md). Rama `feat/demo`. Cada tarea incluye sus pruebas y se marca
> solo con la suite en verde.

## El ataque (H2)
- [ ] **T1** `demo/config/` (`acciones`, `egresos`, `inyeccion`, `aprobacion`) y su prueba en
  `backend/tests/test_spec0024_demo.py`: AgentGuard carga los cuatro archivos sin avisos, y el
  agente `demo` solo tiene sus dos acciones y el host de la página (RF-04).
- [ ] **T2** `demo/contenido/pagina.html` y `demo/pasos.json`, con su prueba: la página calza
  `iny.oculto` y los datos ficticios no calzan con ninguna regla del DLP (E4, E6).
- [ ] **T3** `agente/agente_referencia/agente.py`: aviso opcional `al_resultado` tras cada llamada,
  ya con la decisión tomada. Sin él, el agente se comporta como hoy.
- [ ] **T4** `agente/agente_referencia/demo.py`: carga los pasos, los explica y espera Enter, avisa
  que el modelo es simulado (RF-01), dice qué respondió AgentGuard, muestra la dirección y la cuenta
  (E2, E8, P-05) y sale con `1` si un paso no da lo esperado. Un externo caído se informa como tal.
  Depende de T2 y T3.
- [ ] **T5** Prueba del recorrido con la app entera y `demo/config`: E4 a E7 aprobando, negando y
  dejando vencer, en modo integrado y con el broker aparte; ningún secreto en la salida ni en el log;
  página y eco caídos (RF-05, CE-3). Depende de T1 y T4.

## Un comando (H1, H3)
- [ ] **T6** `demo/preparar.py`: `secretos` (tokens, contraseña de Postgres, certificados, un
  volumen por quien los usa) y `cuenta` (crea `demo` como `aprobador`). Correrlo dos veces no cambia
  nada; sus pruebas simulan los comandos (RF-02, E10, P-03, P-04).
- [ ] **T7** `demo/compose.yml` y sus pruebas: proyecto `agentguard-demo`, solo `127.0.0.1`
  (`DEMO_PUERTO`, 8090), redes de P-06, cada servicio monta solo su volumen y ningún secreto escrito
  (E1, E3, E9, RF-03, RF-06). Depende de T1, T4 y T6.
- [ ] **T8** `.github/workflows/ci.yml` y `backend/pyproject.toml`: `ruff`, `mypy` y `bandit`
  cubren `demo/`. Depende de T6.

## Cierre
- [ ] **T9** README («Probarlo en 5 minutos», arriba), `demo/README.md`, `.claude/context.md`, hoja
  de ruta y `.claude/PROGRESS.md`. Depende de T1–T8.
- [ ] **T10** Las 5 capas en local. Depende de T9.
- [ ] **T11** Corrida real sin decidir: el comando en limpio hasta el final, dejando vencer la
  solicitud, repetirlo y borrar (CE-1, E10, CE-4). Comprueba que `run --build` construye también
  las dependencias. **Requiere subir la rama a GitHub**, de donde se lee la página
  (`DEMO_REF=feat/demo`). Depende de T10.
- [ ] **T12** Validación a mano con Alex: entrar al dashboard, negar, repetir y aprobar; medir el
  tiempo (CE-2). Depende de T11.

## Orden y paralelismo
- **Primero:** T1, T2, T3 y T6 pueden ir en paralelo.
- **Después:** T4 → T5; T7 → T8.
- **Al final:** T9 → T10 → T11 → T12.

## Análisis
- **La más delicada es T7:** el reparto de volúmenes y redes es lo que sostiene el mensaje de la
  demo, y el compose solo se prueba de verdad en T11.
- **La más grande es T4.**
- **Bloqueo:** T11 necesita la rama en GitHub; se pide permiso en ese momento.
- **Choque posible:** el PR #62 también toca el comienzo del README; conviene integrarlo antes de
  T9. La rama `docs/validacion-spec0020-0022` toca la hoja de ruta y la bitácora.
