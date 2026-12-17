# Tareas — SPEC-0025 Bandeja de aprobación al día

> Estado: **aprobadas** (2026-12-16). Cada tarea lleva sus pruebas y no se marca con pruebas en
> rojo.

## Sesión: las consultas automáticas no la renuevan (base de H1)
- [x] **T1** `renovar` en `backend/app/identidad/dependencias.py`, `servicio.py` y `almacen.py`, y
  en el doble `backend/tests/dobles/personas.py`. Pruebas nuevas en
  `backend/tests/test_spec0025_sesion.py`: vence pese a las automáticas, las demás renuevan, la
  marca no revive una sesión vencida ni salta el rol o el CSRF, y vale en cada ruta con sesión
  que se consulta sola. (E14, E15, RF-06)
- [x] **T2** Prueba contra Postgres en `backend/tests/test_spec0025_integracion.py`: la sentencia
  con `renovar` verdadero y falso. Depende de T1.
- [x] **T3** `consultaAutomatica(ruta)` en `frontend/src/api/cliente.ts` (la cabecera, en
  `identidad.ts`), con prueba en `frontend/src/api/cliente.test.ts`. (E14)

## H1 y H2 — Bandeja al día sin decidir lo que no se quería
- [x] **T4** `frontend/src/bandeja.ts` y `bandeja.test.ts`: `fusionar`, quitar la decidida, aviso
  del enlace con tarjeta a la vista, texto de cierre y de datos viejos, e intervalo según haya
  opinión pendiente. (E6–E9, D-1, D-3, D-5)
- [x] **T5** Ciclo de actualización en `frontend/src/paginas/Aprobacion.tsx`: temporizador único,
  pestaña oculta, una a la vez, respuestas atrasadas y datos viejos. Reemplaza el refresco de la
  opinión. (E1, E3–E5, E9, RF-01, RF-02) Depende de T3 y T4.
- [x] **T6** Tarjetas cerradas y recién llegadas en `Aprobacion.tsx` y `estilos.css`. (E7, E8,
  E16, RF-03) Depende de T5.
- [x] **T7** Contador del menú en `frontend/src/App.tsx`: consulta marcada y al día con la bandeja.
  (E2) Depende de T5.

## H3 — «Vencidas»
- [x] **T8** Cifra en `frontend/src/aprobacion.ts`; la prueba de `aprobacion.test.ts` que sumaba
  las canceladas cambia a propósito. (E10, E11)

## H4 — Ver la clave
- [x] **T9** Botón en `frontend/src/paginas/Ingreso.tsx` y `estilos.css`. Sin lógica que probar
  aparte: se valida en el navegador. (E12, E13)

## Cierre
- [x] **T10** `.claude/context.md` (§1, identidad) y nota en `docs/specs/0009-identidad/spec.md`
  (E3 y E20). Depende de T1.
- [x] **T11** Las 5 capas en local. Depende de T1–T10.
- [x] **T12** Evaluación independiente (subagente nuevo, sin esta conversación). Depende de T11.
- [x] **T13** Validación a mano con Alex y la demo: CE-1 a CE-4, pestaña oculta y API detenida.
  Depende de T12.

## Correcciones de la evaluación independiente
Alex pidió corregir H1–H8 y H10–H12, con H2. Quedan sin corregir H9 (el enlace de firma de una
tarjeta recién llegada solo abre una página) y el adelanto del contador del menú (inherente a
tener dos consultas). T13 pasa a depender de T18.
- [x] **T14** `frontend/src/cicloBandeja.ts` y sus pruebas: el ciclo de actualización.
  (H3, H4, H5, H8, H11, H12)
- [x] **T15** `frontend/src/bandeja.ts` y `aprobacion.ts`: horas y textos de cierre, y la opinión
  de una tarjeta cerrada. (H7, H11)
- [x] **T16** `Aprobacion.tsx` y `estilos.css`: sitio reservado, línea de estado y foco.
  (H1, H2, H5, H6) Depende de T14 y T15.
- [x] **T17** `Ingreso.tsx`: el botón no cambia nada mientras se envía. (H10)
- [x] **T18** Barrido de anchos en el navegador, pruebas de mutación y las 5 capas otra vez.
  Depende de T14–T17.

## Orden y paralelismo
```
T1 ─ T2 ─────────────────┐
T1 ─ T10 ────────────────┤
T3 ─┐                    │
T4 ─┴─ T5 ─ T6 ─ T7 ─────┼─ T11 ─ T12 ─ T13
T8 ──────────────────────┤
T9 ──────────────────────┘
```
T5, T6 y T7 van en secuencia. T6 y T9 tocan `estilos.css`, uno después del otro.

## Análisis
- **Bloqueos:** ninguno. T2, T11 y la demo necesitan Docker.
- **Pruebas existentes que tocan lo que cambia:** `test_spec0009_servicio.py`,
  `test_spec0009_integracion.py`, `aprobacion.test.ts` e `identidad.test.ts`. La demo en `pytest`
  no envía la cabecera y no cambia.
- **Sin prueba automática** (no hay pruebas de componentes): lo que pasa en pantalla en E1,
  E3–E5, E7, E12, E13 y E16. Se valida en T13.
- **Tamaño:** T5 es la más grande; si crece, se separa la carga inicial del ciclo.
