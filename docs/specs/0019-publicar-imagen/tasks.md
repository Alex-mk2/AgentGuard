# SPEC-0019 — Tareas

> [spec](spec.md) · [plan](plan.md)

## H1 — Publicar al integrar
- [x] T1. `despliegue/trivy.sh` con el criterio de Trivy; la capa `imagen` de `ci.yml` lo usa.
- [x] T2. `despliegue/publicar/publicar.sh`: `subir` y `mover-main` (RF-04, RF-05).
- [x] T3. `.github/workflows/publicar.yml`: `comprobar` y `publicar` (E1–E4, E6, RF-01 a RF-03).
- [x] T4. `backend/tests/test_spec0019_publicar.py` y `PyYAML` en `requirements-dev.txt`.

## H2 — Saber de dónde salió
- [x] T5. Atestación y etiquetas OCI (E5, E6), dentro de T3.

## H3 — Correrla sin construir
- [x] T6. `docker-compose.imagen.yml` (E7, E8).
- [x] T7. `README.md` y `.claude/context.md`.

## Validación
- [x] T8. Suite del backend, lint, tipos y auditoría en local; `comprobar` en el PR.
- [x] T9. Primera publicación y pasos manuales del [plan](plan.md#validación-manual-alex), tras
  integrar (Alex, 2026-12-13).

### Resultado de T9 (commit `cf637a1`, digest `sha256:5cbc2e1f…`)
- El primer intento de `publicar` subió las capas y falló con `denied` al escribir el manifiesto.
  Relanzar solo ese job, sin cambios, publicó, atestó y movió `main`. Causa sin comprobar.
- El paquete quedó público sin tocar nada: el paso 2 del plan no hizo falta.
- `docker pull` sin sesión y `gh attestation verify` pasan; para una imagen construida en local la
  API de atestaciones responde `404`.
- El stack levantó con la imagen publicada (`app` y `broker` `healthy`) y el dashboard muestra las
  6 acciones disponibles.
