# SPEC-0007 — Tareas

> Estado: **aprobado** (Alex, 2026-11-29) · Spec: [spec.md](spec.md) · Plan: [plan.md](plan.md)

| # | Tarea | Archivos | Depende de | Historia | Hecha |
|---|---|---|---|---|---|
| T1 | `consumir_por_huella` en el contrato, en Postgres (subconsulta `FOR UPDATE … LIMIT 1`) y en el doble en memoria | `app/aprobacion/almacen.py`, `tests/dobles/aprobaciones.py` | — | D-01, E15 | ✅ |
| T2 | `Puerta.exigir(..., por_huella=False)`: intenta consumir por huella antes de crear la solicitud; auditoría `boleto-usado` | `app/aprobacion/puerta.py` | T1 | D-01, E15, E16 | ✅ |
| T3 | Broker: `ejecutar(..., por_huella=False)` hasta `_aprobar` | `app/secretos/broker.py` | T2 | E10, E15 | ✅ |
| T4 | Egreso web: `pedir(..., por_huella=False)` hasta `_aprobar` | `app/egresos/web.py` | T2 | E8, E15 | ✅ |
| T5 | `MCP_ORIGENES` en la configuración y en `.env.example` | `app/core/config.py`, `.env.example` | — | E6 | ✅ |
| T6 | Protocolo: modelos JSON-RPC acotados, códigos de error, versiones y negociación | `app/mcp/protocolo.py` | — | E1, E3, E5, RF-02 | ✅ |
| T7 | Herramientas: `tools/list` (catálogo filtrado por sesión + `agentguard_web`) y traducción de resultados y errores | `app/mcp/herramientas.py` | T6 | E7–E9, E11, E12, E14 | ✅ |
| T8 | `ServidorMcp`: initialize, ping, tools/list, tools/call, cerrar, estado, contadores y poda por `al_cerrar` | `app/mcp/servidor.py`, `app/mcp/__init__.py` | T3, T4, T7 | H1–H5 | ✅ |
| T9 | Rutas: Origin → token → JSON → sesión → versión; `POST/GET/DELETE /mcp`, `GET /mcp/estado`; armado en `main` | `app/mcp/rutas.py`, `app/main.py` | T5, T8 | E1–E6, E17, E18 | ✅ |
| T10 | Pruebas unitarias del protocolo y del transporte (cada fila de la tabla de errores del plan) | `tests/test_spec0007_protocolo.py`, `tests/test_spec0007_transporte.py`, `tests/mcp_util.py` | T9 | E1–E6, RF-02 | ✅ |
| T11 | Pruebas de punta a punta por MCP: catálogo, llamada con secreto limpiado, rechazos `isError`, contaminación → pendiente → aprobar → una sola salida, boleto por huella (otra huella, otra sesión, vencido, carrera), `DELETE` cancela | `tests/test_spec0007_api.py` | T9 | H2–H5, D-01 | ✅ |
| T12 | Arquitectura: `app.mcp` en las reglas de dependencias; REST sin cambios (las pruebas de SPEC-0006 siguen pasando sin tocarlas) | `tests/test_spec0004_sistema.py` | T9 | RF-01 | ✅ |
| T13 | Integración: `consumir_por_huella` contra Postgres, con dos conexiones compitiendo | `tests/test_spec0007_integracion.py` | T1 | D-01 | ✅ |
| T14 | Frontend: estado del servidor MCP con lógica probada y tarjeta en el panel de inicio | `frontend/src/{mcp,mcp.test}.ts`, `frontend/src/paginas/Estado.tsx` | T9 | E18 | ✅ |
| T15 | Documentación: cómo conectar un cliente (Claude Code, `curl`), fila y diagrama en el README, `context.md` §1–§2, hoja de ruta y bitácora | `README.md`, `.claude/context.md`, `docs/specs/hoja-de-ruta.md`, `.claude/PROGRESS.md` | T1–T14 | — | ✅ |
| T16 | Validación manual: `curl` contra httpbin con la imagen endurecida y Claude Code real (contaminar → pendiente → aprobar → reintento) | — | T1–T15 | criterios de éxito | ✅ `curl`: 16/16 con httpbin real (2026-11-29). Claude Code real (2026-11-30), con la red aislada de SPEC-0008: la página llegó al modelo tras fix/mcp-contenido; contaminada → pendiente → aprobada → reintento `200` con `Bearer [SECRETO]`; la misma llamada otra vez → solicitud nueva; negada → no se ejecuta; el token no aparece en los logs |

## Análisis
- **Ruta crítica:** T1 → T2 → T3/T4 → T8 → T9 → T10/T11. El resto cuelga de ahí.
- **En paralelo:** T5 y T6 desde el inicio (no tocan nada existente); T3 y T4 entre sí (archivos
  distintos); T13 apenas termina T1; T14 en paralelo con T10–T12.
- **En secuencia por archivo compartido:** T8 y T9 tocan `app/mcp/__init__.py`; T9 y T5 no
  comparten archivo pero T9 lee la setting nueva.
- **Bloqueos:** ninguno externo. T16 necesita httpbin (red real) y Claude Code; si httpbin no
  responde, se usa el mismo destino de prueba que en SPEC-0006.
- **Omisiones revisadas:** la versión de `serverInfo` sale de `app.core.version`; el `Accept` sin
  `application/json` (`406`) entra en T10; los contadores de `/mcp/estado` no guardan argumentos.
- **Tamaño:** T11 es la más grande; si crece, se parte en catálogo/llamadas y en aprobación.
  T8 queda acotada porque la lógica de negocio ya vive en el broker y el egreso web.
- **Riesgo de regresión:** T2–T4 tocan el camino de REST; el valor por defecto `False` y la suite
  de SPEC-0006 intacta (T12) lo cubren.
