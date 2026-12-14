# SPEC-0022 — Tareas

> [Spec](spec.md) · [Plan](plan.md). Se marcan al terminarlas. Cada tarea cierra con las pruebas de su
> lado en verde (backend: ruff, mypy y pytest; frontend: `npm test`). `app/`, `db/` y `tests/` están
> en `backend/`.

## H1 y H2 — La opinión llega sin estorbar (backend)
- [x] **T1** `app/opinion`: `aprobacion` en la configuración, `MarcasModelo`, instrucción
  `APROBACION`, `para_aprobacion`, `marcas_en_fondo` y `estado()`. `tests/opinion_util.py`: el modelo
  falso responde marcas. (E1, E5, RF-01–RF-03)
  Prueba: `tests/test_spec0022_opinion.py`: respuesta válida, cada falla de E10 de SPEC-0013, apagada,
  caché, cola llena, y que el modelo ve solo método, destino y parámetros truncados.
- [x] **T2** `db/postgres/006_opinion_aprobacion.sql`, `app/aprobacion/modelos.py`,
  `app/aprobacion/almacen.py` y `tests/dobles/aprobaciones.py`: campos, `anotar_opinion` y `opinion`
  en `para_aprobador`. (E4, E8, RF-04)
  Prueba: `tests/test_spec0022_almacen.py` e `..._integracion.py`: se anota solo en una pendiente, el
  `CHECK` rechaza otro código y `para_agente` no la trae.
- [x] **T3** `app/aprobacion/puerta.py`: pedir la opinión en una solicitud nueva, conjunto en curso,
  auditoría de la decisión y `estado()["opinion"]`. (E5, E7–E9, RF-06) Depende de T2.
  Prueba: `tests/test_spec0022_puerta.py`: la repetida no vuelve a consultar, la respuesta tardía se
  descarta, base caída al anotar, `opinador` que lanza, reinicio → `sin_opinion`.
- [x] **T4** `app/main.py`: conectar `opinador`. (RF-01, RF-04) Depende de T1 y T3.
  Prueba: `tests/test_spec0022_api.py`: con el modelo colgado el `202` no espera; el `202` y la
  consulta del agente no traen la opinión; sin configuración la respuesta es la de hoy.
- [x] **T5** Regla de oro: con un modelo que no marca nada, que marca todo, caído y con basura, las
  suites de SPEC-0006, 0014, 0015 y 0021 deciden igual. Depende de T4.
  Prueba: ampliar `tests/test_spec0013_regla_de_oro.py` o sumar la de 0022 con el mismo mecanismo
  (`AGENTGUARD_PRUEBA_OPINION`).

## H1 y H3 — Verlo (frontend)
- [x] **T6** `frontend/src/aprobacion.ts`: tipo `opinion`, textos de cada marca y estado y
  `esperaOpinion()`. (E2–E4)
  Prueba: `aprobacion.test.ts`: cada estado, sin la clave, marca desconocida ignorada y que ningún
  texto dice que la acción es segura.
- [x] **T7** `frontend/src/paginas/Aprobacion.tsx` y `estilos.css`: bloque en la tarjeta y en las
  decididas, sin verde, y refresco cada 3 s mientras haya una «consultando». (E2–E4, E6, E8) Depende
  de T6.
  Prueba: `npm run build` y T10; el DOM no tiene pruebas en este proyecto.

## Cierre
- [x] **T8** README, `.claude/context.md`, nota en SPEC-0013 (D-02 se resuelve aquí), hoja de ruta y
  `.claude/PROGRESS.md`. Depende de T1–T7.
- [x] **T9** Las 5 capas en local. Depende de T8.
  Resultado (2026-12-14): ruff, mypy, bandit y pip-audit limpios; pytest 1858 pasan (15 omitidas);
  integración 51; frontend 132, build y `npm audit` en 0; Trivy sin HIGH ni CRITICAL con arreglo;
  `verificar.sh` 41 ok (omite gestor, agente de referencia y segunda opinión); gitleaks sin fugas.
- [ ] **T10** Validación a mano con Alex y un modelo real: tiempo hasta que aparece, qué marca y que
  la nota sobrevive al refresco. Requiere confirmar antes de tocar el stack local. Depende de T9.

## Orden y paralelismo
- **Backend:** T1 y T2 pueden ir en paralelo; después T3 → T4 → T5.
- **Frontend:** T6 → T7, en paralelo con el backend (el contrato está en el plan).
- **Al final:** T8 → T9 → T10.

## Análisis
- **La más delicada es T3:** toca la puerta que decide. La cubre T5.
- **Posible ajuste de pruebas existentes** (T1 y T4): las que comparan `estado()` de la segunda
  opinión completo o cuentan consultas al modelo.
- **Sin bloqueos externos** hasta T10, que necesita Ollama en este equipo o en el otro.
