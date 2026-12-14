# SPEC-0020 — Tareas

> [spec](spec.md) · [plan](plan.md)

## H1 — Escanear sin que nadie lo pida
- [x] T1. `despliegue/trivy.sh`: salir con 3 si hay hallazgos y copiarlos a `TRIVY_INFORME`.
- [x] T2. `despliegue/escaneo/escanear.sh` (E1–E3, E8, P-09).
- [x] T3. `.github/workflows/escanear.yml`: `escanear` y `avisar` (E4, RF-01, RF-02, RF-04).

## H2 — Que el aviso no se pierda
- [x] T4. `despliegue/escaneo/avisar.sh` (E5–E7, P-05, P-06).

## H3 — Probar el aviso antes de necesitarlo
- [x] T5. Entrada `imagen` en la corrida a mano (E9), dentro de T3.

## Cierre
- [x] T6. `backend/tests/test_spec0020_escaneo.py`.
- [x] T7. `README.md` (RF-05) y `.claude/context.md`.
- [x] T8. Suite del backend, lint, tipos y auditoría en local; escaneo real en local y en el PR.
- [ ] T9. Pasos manuales del [plan](plan.md#validación-manual-alex-tras-integrar), tras integrar
  (Alex).
