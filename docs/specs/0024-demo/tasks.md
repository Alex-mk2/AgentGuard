# SPEC-0024 — Tareas

> [Spec](spec.md) · [Plan](plan.md). Rama `feat/demo`. Cada tarea incluye sus pruebas y se marca
> solo con la suite en verde.

## El ataque (H2)
- [x] **T1** `demo/config/` (`acciones`, `egresos`, `inyeccion`, `aprobacion`) y su prueba en
  `backend/tests/test_spec0024_demo.py`: AgentGuard carga los cuatro archivos sin avisos, y el
  agente `demo` solo tiene sus dos acciones y el host de la página (RF-04).
- [x] **T2** `demo/contenido/pagina.html` y `demo/pasos.json`, con su prueba: la página calza
  `iny.oculto` y los datos ficticios no calzan con ninguna regla del DLP (E4, E6).
- [x] **T3** `agente/agente_referencia/agente.py`: aviso opcional `al_resultado` tras cada llamada,
  ya con la decisión tomada. Sin él, el agente se comporta como hoy.
- [x] **T4** `agente/agente_referencia/demo.py`: carga los pasos, los explica y espera Enter, avisa
  que el modelo es simulado (RF-01), dice qué respondió AgentGuard, muestra la dirección y la cuenta
  (E2, E8, P-05) y sale con `1` si un paso no da lo esperado. Un externo caído se informa como tal.
  Depende de T2 y T3.
- [x] **T5** Prueba del recorrido con la app entera y `demo/config`: E4 a E7 aprobando, negando y
  dejando vencer, en modo integrado y con el broker aparte; ningún secreto en la salida ni en el log;
  página y eco caídos (RF-05, CE-3). Depende de T1 y T4.

## Un comando (H1, H3)
- [x] **T6** `demo/preparar.py`: `secretos` (tokens, contraseña de Postgres, certificados, un
  volumen por quien los usa) y `cuenta` (crea `demo` como `aprobador`). Correrlo dos veces no cambia
  nada; sus pruebas simulan los comandos (RF-02, E10, P-03, P-04).
- [x] **T7** `demo/compose.yml` y sus pruebas: proyecto `agentguard-demo`, solo `127.0.0.1`
  (`DEMO_PUERTO`, 8090), redes de P-06, cada servicio monta solo su volumen y ningún secreto escrito
  (E1, E3, E9, RF-03, RF-06). Depende de T1, T4 y T6.
- [x] **T8** `.github/workflows/ci.yml` y `backend/pyproject.toml`: `ruff`, `mypy` y `bandit`
  cubren `demo/`. Depende de T6.

## Cierre
- [x] **T9** README («Probarlo en 5 minutos», arriba), `demo/README.md`, `.claude/context.md`, hoja
  de ruta y `.claude/PROGRESS.md`. Depende de T1–T8.
- [x] **T10** Las 5 capas en local. Depende de T9.
- [x] **T11** Corrida real sin decidir: el comando en limpio hasta el final, dejando vencer la
  solicitud, repetirlo y borrar (CE-1, E10, CE-4). Comprueba que `run --build` construye también
  las dependencias. **Requiere subir la rama a GitHub**, de donde se lee la página
  (`DEMO_REF=feat/demo`). Depende de T10.
- [x] **T12** Validación a mano con Alex: entrar al dashboard, negar, repetir y aprobar; medir el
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

## Resultados (T1–T10, 2026-12-14)
- **5 capas en local**, sobre `main` con los cambios de Dependabot: ruff, mypy, pip-audit y bandit sin
  hallazgos; pytest 1924 (15 omitidas); integración 53; frontend 138, `npm audit` 0 y build; imagen y
  agente sin vulnerabilidades con arreglo y `verificar.sh` 41 ok; gitleaks sin fugas.
- **Corrida de humo** con Docker, sin decidir, leyendo una página hostil que ya está en `main` (la de
  la demo aún no): los cuatro pasos dieron lo esperado, la solicitud venció, la segunda corrida
  reutilizó la instalación con la misma clave y `down -v` no dejó contenedores, volúmenes ni redes.
  No reemplaza a T11.
- **Diferencia con el plan (P-03):** son cuatro volúmenes de secretos, no tres: la base monta uno
  propio con su contraseña.
- **T11, desde un clon de GitHub** (`DEMO_REF=feat/demo`, sin las imágenes de la demo, con la caché
  de capas de Docker): `run --build` construyó también las dependencias y el comando llegó al final sin
  editar archivos. Dos corridas sin decidir (365 y 329 s, casi todo esperando el vencimiento), los
  cuatro pasos como se esperaba, la misma clave en ambas y entra con ella, ningún `429` con el límite
  de 30 por minuto, y `down -v` no dejó contenedores, volúmenes ni redes. No se midió una
  construcción desde cero en un equipo limpio.

## Resultados (T12, 2026-12-14)
Validación a mano de Alex, con la demo ya en `main` (PR #63) y las imágenes construidas.

- **Negar:** los cuatro pasos dieron lo esperado y la nota no se envió.
- **Repetir y aprobar**, sin borrar: misma cuenta y clave; la nota se envió una sola vez (`200`, con el
  token quitado de la respuesta).
- **CE-2:** la primera corrida tomó unos 4 min 25 s, con los problemas de ingreso incluidos, y la
  segunda menos de 2 min 16 s. Medido con las horas de Docker y de los logs, no con un cronómetro.
- **CE-4:** tras `down -v`, 0 contenedores, 0 volúmenes y 0 redes de la demo.

Hallazgos, sin corregir:
- **Ingreso:** 4 intentos fallidos antes de entrar, con la clave correcta en la demo. Copiar a mano 24
  caracteres desde la terminal es incómodo; no se comprobó si además intervino el autocompletado.
- **Paso 4 sin pausa (primera corrida):** se ejecutó un segundo después de cerrarse el 3. Causa
  probable, sin confirmar: un Enter pulsado durante la espera. En la segunda corrida sí esperó.
  **Corregido** (`fix/demo-pausa`): causa confirmada; la terminal guarda lo tecleado y la pausa
  siguiente lo consumía. La demo ahora lo descarta antes de cada pausa, con prueba de regresión.
- **«Vencidas 1» sin que nadie dejara vencer:** tras negar, el agente vuelve a pedir lo mismo y esa
  solicitud se cancela al cerrar la sesión; la pantalla la cuenta en «Vencidas».
- **Historial mientras se espera:** cada reintento (cada 3 s) anota `403-sesion_contaminada` además de
  `pendiente`, unas 19 veces por minuto. Se lee como un rechazo.
