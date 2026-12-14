# SPEC-0023 — Tareas

> [Spec](spec.md) · [Plan](plan.md). Rama `feat/historial-auditoria`. Cada tarea incluye sus pruebas
> y se marca solo con la suite en verde. Rutas desde `backend/` salvo que empiecen por otra carpeta.

## Guardar (H1)
- [x] **T1** `db/postgres/007_auditoria.sql`, `app/auditoria/almacen.py` (protocolo y Postgres:
  guardar un lote, listar con filtros por cursor, purgar) y `tests/dobles/auditoria.py`, con su
  prueba de integración (E3, E6, E7, P-08).
- [x] **T2** `app/auditoria/oyente.py`: de un registro de log a un `Evento`, con los campos del
  modelo de datos y el saneado (RF-01, RF-02, P-01, P-04). Un registro que no sirve no lanza.
- [x] **T3** `app/auditoria/servicio.py`: agrupación antes de la cola, cola con tope, guardado por
  lotes, horas de cada repetición, contadores, purga, arrancar y cerrar vaciando las ventanas
  (RF-06, RF-07, P-03, P-05).
  Depende de T1 y T2.
- [x] **T4** `app/core/registro.py`: los loggers de auditoría y de identidad emiten desde `INFO` y
  la consola filtra por `LOG_LEVEL`. La salida con `INFO` y con `WARNING` es la de hoy (E4, P-02).
- [x] **T5** `app/core/config.py` y `.env.example`: `AUDITORIA_RETENCION_DIAS` (RF-05).

## Consultar y conectar (H2)
- [x] **T6** `app/auditoria/rutas.py`: `crear_router(lector)` con eventos y estado. Sin sesión o con
  token de agente `401`, base caída `503`, sin rutas que escriban (E5–E8, RF-04, RF-07). Depende de
  T1 y T3.
- [x] **T7** `app/main.py`: crear el historial (`crear_app(auditoria=…)`), montar las rutas y
  arrancarlo y cerrarlo en orden en el ciclo de vida. `test_spec0004_sistema` suma la regla de
  `auditoria`, y una prueba falla si un logger de auditoría de `app/` (fuera del broker) no está en
  la lista del oyente (P-01, P-07). Depende de T3–T6.

## Personas y cuentas (H1, H3)
- [x] **T8** `app/identidad/servicio.py`: los tres logs de ingreso llevan sus datos en `extra`, sin
  cambiar el texto (E1). Depende de T2 y T4.
- [x] **T9** `app/identidad/__main__.py`: tras crear, cambiar clave o rol, activar o desactivar,
  guarda el evento sin la clave; si falla, avisa y el cambio queda (E9, P-06). Depende de T1.
- [x] **T10** Pruebas de punta a punta: cada parte deja su evento (CE-1), tras una avalancha de
  rechazos la ejecución queda registrada (CE-7), con la base caída las respuestas no cambian (RF-03)
  y la batería de ataques deja 0 secretos en el historial (CE-5). Depende de T7 y T8.

## Pantalla (H2)
- [x] **T11** `frontend/src/historial.ts` y su prueba: filtros a consulta, textos de cada parte,
  filas agrupadas (`veces`), paginación y estado del guardado.
- [x] **T12** `frontend/src/paginas/Historial.tsx`, `rutas.ts`, `App.tsx`, `componentes.tsx` y
  `estilos.css`: pantalla `/historial` con su entrada de menú e ícono, y las horas desplegables
  (E5–E7, E6b, RF-07). Depende de T11.

## Cierre
- [x] **T13** README, `.claude/context.md`, nota en SPEC-0003 (D-03), hoja de ruta y
  `.claude/PROGRESS.md`. Depende de T1–T12.
- [x] **T14** Las 5 capas en local. Depende de T13.
  - Hecha el 2026-12-14: ruff, mypy, bandit y pip-audit limpios; `pytest` 1904 pasan y 15 se
    omiten; integración 53; frontend 138 pruebas, build y `npm audit` 0; imagen con Trivy sin
    HIGH/CRITICAL con arreglo y `verificar.sh` en verde con `aprobadores.yml`; gitleaks limpio.
    Quedan para el CI las lecturas de `/proc/<pid>/environ` desde el host.
- [ ] **T15** Mediciones con Postgres local: mediana de una acción con y sin historial (CE-3) y
  primera página con 100.000 eventos (CE-4). Depende de T10.
- [ ] **T16** Validación a mano con Alex: acciones, un bloqueo y un ingreso fallido; recrear `app` y
  verlos (CE-2). Requiere confirmar antes de tocar el stack local. Depende de T14 y T15.

## Orden y paralelismo
- **Primero:** T1, T2, T4 y T5 pueden ir en paralelo.
- **Después:** T3 → T6 → T7; T8 y T9 → T10.
- **Pantalla:** T11 → T12, en paralelo con el backend (el contrato está en el plan).
- **Al final:** T13 → T14 → T16; T15 en cuanto esté T10.

## Análisis
- **La más delicada es T4:** cambia cómo se filtra el log de toda la app. Va con pruebas que
  comparan la salida.
- **La más grande es T3.** Si crece, la agrupación sale a su propia tarea.
- **Choque posible:** la rama `docs/validacion-spec0020-0022` toca la hoja de ruta y la bitácora;
  conviene integrarla antes de T13.
- **Sin bloqueos externos** hasta T15, que necesita Docker en este equipo o en el otro.
