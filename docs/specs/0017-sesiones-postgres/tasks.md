# SPEC-0017 — Tareas

> Spec: [spec.md](spec.md) · Plan: [plan.md](plan.md). Se marcan al terminarlas. Cada tarea cierra
> con la suite completa en verde. Las rutas son desde la raíz del repo; `app/` y `tests/` están en
> `backend/`.

## Preparación (sin cambiar el comportamiento)
- [x] **T1** Medir en la red aislada la latencia p50 de una acción con la imagen de `main`, para
  comparar al final. (CE-3) Con `main` (300 peticiones desde el agente): leer la sesión
  (`/secretos/herramientas`) 2,14 ms; con `X-AgentGuard-Sesion` 2,08 ms; leer y escribir
  (`/inyeccion/inspeccion` con una señal) 2,61 ms.
- [x] **T2** Sesiones asíncronas, todavía en memoria: `app/inyeccion/sesiones.py`,
  `contencion.py` y `rutas.py`; `await` en `app/secretos/broker.py` y `rutas.py`,
  `app/egresos/web.py` y `app/mcp/servidor.py` y `rutas.py`. Se ajustan
  `test_spec0005_sesiones.py`, `test_spec0006_base.py`, `test_spec0013_*` y `test_spec0003_config.py`.
- [x] **T3** MCP sin diccionario propio: la versión negociada pasa a `Sesion.version_mcp`; el estado
  de MCP cuenta desde las sesiones. (P-07) Depende de T2.
- [x] **T4** `Sesion.huella` como campo; `app/aprobacion/huella.py` la lee. Prueba de que el valor
  no cambia respecto de hoy. (P-03) Depende de T2.

## Almacén (nada lo usa todavía)
- [x] **T5** `db/postgres/005_sesiones_contencion.sql` y `app/inyeccion/almacen.py`: protocolo
  `AlmacenSesiones` y `AlmacenSesionesPostgres` (crear implícita o explícita, leer y tocar,
  contaminar una sola vez, sumar señales, contar, borrar y barrer vencidas). (RF-01, RF-02, P-05)
  Depende de T3, T4.
- [x] **T6** `tests/dobles/sesiones.py` y pruebas de contrato que corren contra el doble y, marcadas
  `integracion`, contra Postgres: `tests/test_spec0017_almacen.py`. La huella de aprobación es
  idéntica tras releer. Depende de T5.

## H1 — La contaminación sobrevive a un reinicio
- [x] **T7** Escribir primero `tests/test_spec0017_reinicio.py`: implícita, explícita y MCP,
  contaminar, crear otra app con el mismo almacén y comprobar que el efecto no se ejecuta. Fallan.
  (E1–E3, CE-1) Depende de T6.
- [x] **T8** `sesiones.py` sobre el almacén, sin diccionarios; sin almacén, `ServicioNoDisponible`.
  `main.py` conecta Postgres y `crear_app` recibe `sesiones=`. Las pruebas pasan el doble.
  `test_spec0004_sistema.py` suma `inyeccion → base` y `test_spec0005_rf04_reinicio_falla_cerrado`
  se reemplaza (la sesión ahora sobrevive). T7 pasa. (P-01, P-02, P-08, RF-03, RF-04, RF-07)
  Depende de T7.
- [x] **T9** Vencimiento con hora de reloj, barrido como mucho cada minuto y aviso de las retiradas,
  también las que vencieron apagado; topes contados en la base; la implícita cerrada a mitad de una
  petición renace contaminada. Pruebas de los casos borde. (E4, E5, RF-05, P-04, P-05) Depende de T8.

## H2 — Sin base no se ejecuta a ciegas
- [x] **T10** Base caída: `503` en broker, egreso web, inspección, sesiones y MCP, sin que nada salga
  a la red; `/health` sigue en `200`. `tests/test_spec0017_base_caida.py`. (D-01, E6, E8, CE-2)
  Depende de T8.
- [x] **T11** Fallo al guardar la marca después de enviar: `424` en el broker y el egreso web, error
  de herramienta por MCP, sin entregar el contenido. Pruebas en el mismo archivo. (D-02, E7, P-06)
  Depende de T10.

## H3 — Quien opera limpia una sesión
- [x] **T12** Botón «Cerrar» en la sesión implícita de `/modulos/inyeccion`, solo para aprobadores y
  con confirmación: `frontend/src/inyeccion.ts`, `paginas/Inyeccion.tsx` e `inyeccion.test.ts`.
  (E9) Independiente del backend.

## Despliegue y documentación
- [x] **T13** Prueba de integración de punta a punta con Postgres real
  (`test_spec0017_integracion.py`): dos arranques de la app completa comparten la base. Las
  suites que vacían `aprobaciones` no tocan sesiones (tablas independientes): no hace falta vaciar
  `sesiones_contencion` ahí. Depende de T11.
- [x] **T14** `despliegue/red-aislada/verificar.sh` (sección 13): abrir y contaminar una sesión
  explícita y la implícita, comprobar en la base que la marca existe y que no guarda el id, reiniciar
  `app` y ver que la misma sesión sigue conocida y con su marca original; con la base detenida, la
  acción y la inspección dan `503` y `/health` sigue en `200`. El agente de demostración solo tiene una
  acción de lectura: que una sesión contaminada pierda las acciones con efecto lo prueba
  `test_spec0017_reinicio.py` (CE-1), no el script. Depende de T11.
- [x] **T15** README, `.claude/context.md`, hoja de ruta, `.claude/PROGRESS.md` y nota en SPEC-0005
  RF-04 y SPEC-0007 RF-05. Depende de T11, T12.

## Validación
- [x] **T16** Las 5 capas en local. Depende de T13, T14, T15.
- [x] **T17** Latencia p50 contra la de T1 (CE-3: menos de 5 ms más). Primera medición: lectura+escritura
  8,48 ms (+5,9 ms): cada `UPDATE` de `tocar` esperaba el fsync. Corregido: `tocar` lee y renueva solo
  pasado 1/30 del TTL. Final (p50, antes → ahora): leer sin cabecera 2,14 → 1,74 ms; leer con sesión
  2,08 → 2,70 ms (+0,6); leer y escribir 2,61 → 5,97 ms (+3,4). Cumple.
- [x] **T18** **Con Alex:** contaminar una sesión, reiniciar el stack local, verla en
  `/modulos/inyeccion` y cerrarla desde ahí. Depende de T16. **Resultado** (2026-12-13): la
  implícita contaminada por contenido web siguió igual tras reiniciar `app`, y se cerró con el
  botón (`204`). Detalle visto: la auditoría del cierre pone a la persona en `agente` y no nombra
  la sesión.

## Análisis
- **Ruta crítica:** T2 → T3 → T5 → T6 → T7 → T8 → T9 → T10 → T11 → T13 → T16.
- **En paralelo:** T4 con T3; T12 en cualquier momento; T14 con T13.
- **La más grande: T2.** Toca cuatro módulos a la vez porque una firma asíncrona no se puede cambiar
  a medias; va sola y sin cambios de comportamiento para poder revisarla aparte.
- **La de más riesgo: T8**, donde cambia el comportamiento. Por eso sus pruebas se escriben antes.
- **Bloqueos:** ninguno. Las pruebas de integración y `verificar.sh` necesitan Docker.
- **Entrega:** un solo PR. Entre T8 y T11 los fallos de base todavía no responden como pide la spec.
