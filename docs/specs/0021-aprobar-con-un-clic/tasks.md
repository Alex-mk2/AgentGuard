# SPEC-0021 — Tareas

> Spec: [spec.md](spec.md) · Plan: [plan.md](plan.md). Se marcan al terminarlas. Cada tarea cierra
> con las pruebas de su lado en verde (backend: ruff, mypy y pytest; frontend: `npm test`). Las rutas
> son desde la raíz del repo; `app/` y `tests/` están en `backend/`. Las tareas que tocan el mismo
> archivo van en secuencia.

## H1 — Del aviso a la solicitud (backend)
- [x] **T1** `app/aprobacion/config.py`: `url_dashboard` opcional en `ConfiguracionAprobacion`, con su
  validación propia (https cualquiera; http solo `localhost`, IP privada o nombre sin puntos; sin
  usuario, query ni fragmento; ASCII imprimible sin espacios, hasta 200; sin barra final; errores
  que no repiten el valor). (RF-01, P-02)
  Prueba: `tests/test_spec0021_aviso.py`, caso de configuración válida e inválida.
- [x] **T2** `app/aprobacion/puerta.py`: `_notificar` agrega ` Ábrela: <url>/modulos/aprobacion?solicitud=<prefijo>`
  al final, sin punto, solo con `url_dashboard` y un prefijo que cumpla `^[A-Za-z0-9_-]{8}$`; sin
  ellos el texto es idéntico al de hoy. (E1, E6, RF-02, P-01) Depende de T1.
  Prueba: mismo archivo; cadena exacta con y sin URL, sin el id completo ni los parámetros, y prefijo
  anómalo sin enlace.
- [x] **T3** `app/aprobacion/puerta.py`: `estado()` suma `enlace_aviso` (bool, nunca la URL). (RF-05,
  P-06) Depende de T2 (mismo archivo).
  Prueba: mismo archivo; verdadero, falso y la URL ausente de la respuesta.
- [x] **T4** Pruebas de API en `tests/test_spec0021_aviso.py`: con la API de `test_spec0006_api`, un
  `202` real con `url_dashboard` entrega el aviso con el prefijo de esa solicitud, y
  `GET /modulos/aprobacion?solicitud=ab12CD34` entrega `index.html`. Depende de T3.
- [x] **T5** `config/aprobacion.ejemplo.json` con `url_dashboard` de ejemplo (y `max_largo` ≥ 1000
  indicado en la acción `avisos.aprobacion`, que ya lo tiene); confirmar que la prueba que carga el
  ejemplo sigue en verde. Depende de T1.

## H1 — Del aviso a la solicitud (frontend)
- [x] **T6** `frontend/src/aprobacion.ts`: `leerEnlace(search)`, `buscarSolicitud(solicitudes,
  prefijo)` (pendiente, cerrada, ambigua, ninguna) y los textos de cada caso sin eco del valor;
  `EstadoAprobacion.enlace_aviso?: boolean` aceptado por `esEstado`. (E3–E5, RF-04, P-03, P-04, P-06)
  Prueba: `aprobacion.test.ts` (`node --test`): sin parámetro, válido, largo de más o de menos, fuera
  del patrón, repetido, mayúsculas y minúsculas distintas; los cuatro resultados de la búsqueda
  (incluida la lista vacía); el texto de cada caso no contiene el valor recibido.
- [x] **T7** `frontend/src/paginas/Aprobacion.tsx` y `estilos.css`: leer el prefijo al montar, derivar
  el resultado en cada render, resaltar la tarjeta (`resaltada` y el rótulo «Es la del aviso»),
  desplazar y enfocar una sola vez tras la primera carga (sin movimiento suave con
  `prefers-reduced-motion`), aviso de cerrada con estado, hora y quién decidió, avisos de ambigua e
  inválida, y «, con enlace» en la línea de avisos. (E2–E5, P-05) Depende de T6.
  Prueba: `npm run build` (tipos) y la validación a mano de T10; el DOM no tiene pruebas en este
  proyecto.

## Documentación
- [x] **T8** Documentar: `.claude/context.md` (§1 módulo 5: «aviso con enlace a la solicitud»),
  README (la clave `url_dashboard` y la nota de `max_largo` y de la ruta base), una nota en
  SPEC-0006 (E13 y D-03 apuntan a SPEC-0021), `docs/specs/hoja-de-ruta.md` y `.claude/PROGRESS.md`.
  Depende de T1–T7.

## Cierre
- [x] **T9** Suite completa: ruff (lint y formato), mypy, bandit, pip-audit, `pytest` (también
  `-m integracion`), `npm test`, `npm run build`, `npm audit` y gitleaks. Las pruebas de SPEC-0006,
  0009, 0014 y 0015 pasan **sin tocarlas** (CE-3). Depende de T1–T8.
  Resultado: ruff y mypy limpios, bandit 0, pip-audit sin vulnerabilidades, pytest 1731 pasan
  (15 omitidas), integración 48, frontend 125 pruebas, build y `npm audit` en 0, gitleaks sin fugas
  (110 commits). Contra `main` solo cambió un archivo de pruebas, el nuevo (CE-3).
- [ ] **T10** Validación a mano con Alex (CE-4), junto con la T18 de SPEC-0017 para reconstruir el
  stack una sola vez: `url_dashboard` a `http://localhost:8000`, una solicitud pendiente del agente de
  demo y abrir `/modulos/aprobacion?solicitud=<prefijo>` con sesión, sin sesión, ya decidida y con un
  prefijo inventado o con otra forma. Requiere confirmar antes de tocar el stack local. Depende de T9.

## Orden y paralelismo
- **Backend:** T1 → T2 → T3 → T4; T5 sale de T1.
- **Frontend:** T6 → T7. No depende del backend: puede ir en paralelo con T1–T5 (archivos distintos).
- **T8** al final de ambos; **T9** y **T10** cierran.
- Ninguna tarea es grande: la más pesada es T7 (un componente).

## Análisis
- **Bloqueo posible:** T10 necesita que Alex reconstruya su stack local; si no puede, T1–T9 quedan
  entregables y T10 pasa a pendiente, como T18 de SPEC-0017.
- **Omisión revisada:** la spec no pide cambios en `App.tsx` ni en `Ingreso.tsx` (E2 ya se cumple); se
  comprueba en T10, no se programa.
- **Sin tareas de seguridad aparte:** el enlace no agrega rutas ni permisos; lo cubre CE-3 en T9.
