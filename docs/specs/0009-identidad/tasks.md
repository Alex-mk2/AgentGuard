# SPEC-0009 — Tareas

> Estado: **aprobado** (Alex, 2026-11-30) · Spec: [spec.md](spec.md) · Plan: [plan.md](plan.md)

| # | Tarea | Archivos | Depende de | Historia | Hecha |
|---|---|---|---|---|---|
| T1 | Migración: tablas `personas` y `sesiones_personas` con sus `CHECK`, FK en cascada e índice | `backend/db/postgres/002_identidad.sql` | — | RF-01, E2, E16 | ✅ |
| T2 | Claves: `derivar` y `verificar` con scrypt (formato con parámetros, `compare_digest`), hash de relleno, reglas de clave (≥ 12, distinta del usuario). Pruebas unitarias | `backend/app/identidad/claves.py`, `backend/tests/test_spec0009_claves.py` | — | E13, E14 | ✅ |
| T3 | Almacén: `Protocol` + `AlmacenPostgres` (crear, cambiar clave, rol o estado y cerrar sus sesiones en la misma transacción; abrir sesión y podar las vencidas; validar en una sentencia; cerrar; listar) y un doble en memoria para las pruebas | `backend/app/identidad/almacen.py`, `backend/tests/identidad_util.py` | T1 | E2, E3, E15, RF-02 | ✅ |
| T4 | Servicio `Identidad`: ingresar (semáforo de 4, `to_thread`, relleno para el usuario inexistente), `persona_de(cookie)` con rechazo previo por forma, cerrar; límites de E17 con ventana deslizante y tope de claves; reloj inyectable. Pruebas por escenario | `backend/app/identidad/servicio.py`, `backend/tests/test_spec0009_servicio.py` | T2, T3 | E1, E3, E17, RF-03 | ✅ |
| T5 | Dependencias `lector` y `aprobador`: cookie, rol, CSRF (cabecera y `Origin`) en `POST`/`DELETE`; excepciones `SinPersona`/`SinPermiso` y su manejador; `Cache-Control: no-store` | `backend/app/identidad/dependencias.py`, `backend/app/identidad/__init__.py` | T4 | E9, E10, E18, E19 | ✅ |
| T6 | Rutas `POST`/`DELETE /identidad/sesion` y `GET /identidad/yo` (cookie `__Host-agentguard`, `422` sin reflejar, `429` con `Retry-After`); `crear_identidad` y registro en `crear_app` | `backend/app/identidad/rutas.py`, `backend/app/main.py`, `backend/tests/test_spec0009_api.py` | T5 | E1, E4, E19 | ✅ |
| T7 | Cambiar las 9 rutas administrativas a `Depends(lector/aprobador)`: `secretos`, `egresos`, `inyeccion` (estado y cierre, con el agente dueño), `aprobacion` (bandeja, consulta, decisión, estado), `mcp` (estado) | `backend/app/{secretos,egresos,inyeccion,aprobacion,mcp}/rutas.py` | T6 | E9–E11, RF-05 | ✅ |
| T8 | El usuario en las decisiones: `Puerta.decidir(…, por=)`, `Contencion.cerrar(…, por=)` y su auditoría en el log | `backend/app/aprobacion/puerta.py`, `backend/app/inyeccion/contencion.py`, `backend/app/inyeccion/sesiones.py` | T7 | E6–E8 | ✅ |
| T9 | Retiro del token de administración: `Identidades` ya no lo guarda; aviso de variable obsoleta en `/secretos/estado`; sigue en `SENSIBLES` | `backend/app/agentes/identidad.py`, `backend/app/agentes/registro.py`, `backend/app/secretos/broker.py`, `backend/app/arranque.py` | T7 | E11b, D-02 | ✅ |
| T10 | Actualizar las pruebas existentes que usan el token de administración (cambio intencional, con comentario) y sumar la prueba que recorre las 9 rutas (`401` sin sesión, `403` para `lector` en escrituras, `401` con el Bearer viejo); la regla de dependencias de `identidad` | `backend/tests/test_spec000*_*.py`, `backend/tests/test_spec0004_sistema.py`, `backend/tests/test_spec0009_rutas.py` | T7–T9 | E10, E11, RF-04 | ✅ |
| T11 | CLI `python -m app.identidad` (crear, clave, rol, desactivar, activar, listar): `DATABASE_URL[_FILE]`, migra antes de operar, `getpass` con TTY o una línea sin TTY, nunca imprime la clave. Pruebas con el almacén en memoria | `backend/app/identidad/__main__.py`, `backend/tests/test_spec0009_cli.py` | T3 | E12–E16 | ✅ |
| T12 | Integración contra Postgres: migración idempotente, `CHECK`, validación con los dos vencimientos, cierre en cascada, cambio de rol que cierra sesiones | `backend/tests/test_spec0009_integracion.py` | T3, T11 | RF-01, E3, E15 | ✅ |
| T13 | Frontend, lógica: `identidad.ts` (qué pantalla según `yo`, `401`/`403`), cliente con `credentials` y CSRF en escrituras; quitar `cabeceraAdmin`. Pruebas `node --test` | `frontend/src/identidad.ts`, `frontend/src/identidad.test.ts`, `frontend/src/api/cliente.ts`, `frontend/src/secretos.ts`, `frontend/src/secretos.test.ts` | T6 | E5, E18 | ✅ |
| T14 | Frontend, pantallas: `Ingreso.tsx` (con la ayuda para crear la primera cuenta); `App.tsx` y el menú con nombre, rol, «Salir» y el contador (E20); quitar el campo del token de las 4 páginas; ocultar decidir y cerrar al `lector` | `frontend/src/paginas/Ingreso.tsx`, `frontend/src/App.tsx`, `frontend/src/componentes.tsx`, `frontend/src/paginas/{Aprobacion,Egresos,Inyeccion,Secretos}.tsx` | T13 | E5, E9, E20 | ✅ |
| T15 | CI y despliegue: la prueba de `/proc` con `AGENTGUARD_SECRETO_CI_FILE`; quitar `admin_token` de la red aislada (`compose.yml`, `preparar.sh`); `.env.example`, override de ejemplo y comentarios del compose | `.github/workflows/ci.yml`, `despliegue/red-aislada/{compose.yml,preparar.sh}`, `.env.example`, `docker-compose*.yml` | T9 | D-02 | ✅ |
| T16 | Documentación: README (cuentas, roles, cómo crear la primera, scripts con una cuenta `lector`, aviso de la variable eliminada, límite del proxy), `context.md`, SPEC-0006 (el aprobador ya tiene nombre), hoja de ruta y bitácora | `README.md`, `.claude/context.md`, `docs/specs/0006-human-in-the-loop/spec.md`, `docs/specs/hoja-de-ruta.md`, `.claude/PROGRESS.md` | T14, T15 | — | ✅ |
| T17 | Suite completa: ruff, mypy, bandit, pip-audit, pytest, integración, `npm test`, build, gitleaks | — | T1–T16 | criterios de éxito | ✅ 771 unitarias, 24 de integración, 68 de frontend, build, ruff, mypy, bandit |
| T18 | Validación manual con la imagen endurecida (la lista del plan) y CI en verde en el PR | — | T17 | criterios de éxito | ✅ imagen endurecida: CLI en distroless, 11/11 por HTTP, nada sensible en el log; revisada en el navegador por Alex; CI en verde (PR #25) |

## Análisis
- **Ruta crítica:** T1 → T3 → T4 → T5 → T6 → T7 → T10 → T17 → T18. El backend tiene que estar
  completo antes del frontend real, aunque T13 puede empezar apenas T6 fija el contrato.
- **En paralelo:**
  - **Desde el inicio:** T2, porque las claves son puras.
  - **Apenas existe T3:** T11 (la CLI), que solo usa el almacén.
  - **Apenas termina T9:** T15.
  - **Con T7–T10 en curso:** T13 y T14.
- **En secuencia por archivo compartido:**
  - **T7 y T8** tocan los routers y la `Puerta` de `aprobacion` e `inyeccion`: van en ese orden.
  - **T9 y T10:** T9 cambia `agentes/identidad.py`, del que dependen muchas pruebas; T10 las
    ajusta inmediatamente después.
  - **T13 y T14** comparten `secretos.ts` y las páginas: van en orden.
- **Tareas grandes:**
  - **T7 + T10** es el cambio de mayor alcance. Si se complica, T7 se divide en una tarea por
    módulo, cada una con sus pruebas, para que la suite siga en verde entre una y otra.
  - **T14** se divide si hace falta: primero `Ingreso` y `App`; después la limpieza de las 4
    páginas.
- **Bloqueos:**
  - Ninguno externo.
  - T12 necesita el Postgres local (`docker compose up db`).
  - T18 necesita Docker y un navegador.
- **Omisiones revisadas:**
  - Las pruebas que usan `TestClient` con `base_url` `http://` no envían cookies `Secure`: las de
    identidad usan `https://testserver`.
  - La prueba de dependencias de `test_spec0004_sistema.py` necesita la arista nueva.
  - El `.dockerignore` no cambia: la migración ya está en `backend/db/postgres`.
  - La CLI dentro de la imagen distroless usa el venv del `PATH`. Se comprueba en T18.
- **Riesgo de regresión:** medio.
  - Cambia la autenticación de 9 rutas y del frontend completo.
  - Lo acota la prueba que recorre las rutas (T10).
  - Las rutas de agentes no se tocan (RF-05). Sus pruebas actuales deben pasar sin cambios, y
    eso se comprueba en T17.
