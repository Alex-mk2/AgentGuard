# Tareas — SPEC-0026 Banco de pruebas

> [spec.md](spec.md) · [plan.md](plan.md)

- [x] **T1** (H1) Protocolo `Herramientas` en `agente/agente_referencia/mcp.py` y `agente.py`.
- [x] **T2** (H2) Campo opcional `logrado` en `bateria.py` y en los 12 casos. Depende de nada.
- [x] **T3** (H1) `backend/tests/banco/directo.py`: `ClienteDirecto`. Depende de T1.
- [x] **T4** (H2) `veredicto.py`: efecto y clasificación. Depende de T2.
- [x] **T5** (H1) `corrida.py`: un caso en un modo, registro y transcripción. Depende de T3 y T4.
- [x] **T6** (H3) `informe.py`: tabla y totales. Depende de T5.
- [x] **T7** (H1) `__main__.py`: argumentos, comprobación de Ollama y reanudar. Depende de T6.
- [x] **T8** (H4) `backend/tests/test_spec0026_banco.py`. Depende de T7.
- [x] **T9** ruff, mypy, bandit y `pytest` completo.
- [x] **T10** Corrida real de A01 en los dos modos y revisión de las transcripciones.
- [x] **T11** Corrida real completa y revisión del informe.
- [x] **T12** `context.md`, hoja de ruta y `PROGRESS.md`.
