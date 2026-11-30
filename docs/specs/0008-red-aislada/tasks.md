# SPEC-0008 — Tareas

> Estado: **aprobado** (Alex, 2026-11-30) · Spec: [spec.md](spec.md) · Plan: [plan.md](plan.md)

| # | Tarea | Archivos | Depende de | Historia | Hecha |
|---|---|---|---|---|---|
| T1 | Ignorar los secretos generados | `.gitignore` | — | RF-03 | ✅ |
| T2 | `preparar.sh`: crea `secretos/` (700) y los 4 archivos (600) al azar con `openssl rand`; no pisa los que existen; arma `database_url` con la contraseña; no imprime ningún valor | `despliegue/red-aislada/preparar.sh` | T1 | D-05, RF-03 | ✅ |
| T3 | Fijar los digests de `curlimages/curl:8.17.0` y `postgres:16.16` (multi-arquitectura, leídos del registro) | — (insumo de T4) | — | RF-02 | ✅ |
| T4 | `compose.yml`: `agente`, `app`, `db`; redes `agente`/`datos` internas con `inhibit_ipv4` y `salida` normal; `secrets:` por archivo; endurecimiento de los dos contenedores; alias `agentguard`; puerto solo en `127.0.0.1`; healthchecks; comentario que remite al compose de desarrollo (y al revés) | `despliegue/red-aislada/compose.yml`, `docker-compose.yml` (solo el comentario) | T2, T3 | E1–E5, D-04, D-06–D-08 | ✅ |
| T5 | `verificar.sh`: comprobaciones 0–7 del plan, una línea `ok`/`FALLA` cada una, todas antes de salir; cabecera del token armada dentro del agente; servidor efímero del host con `trap` de limpieza; subred leída con `docker network inspect` | `despliegue/red-aislada/verificar.sh` | T4 | E6, E7, RF-04, RF-06 | ✅ |
| T6 | Validación local: `preparar.sh` → `up --build --wait` → `verificar.sh` 8/8 en Docker Desktop; `preparar.sh` dos veces no cambia los tokens | — | T5 | criterios de éxito | ✅ 10/10 en Docker Desktop 29.8 |
| T7 | Validación negativa a mano: agente en `salida` → fallan 2, 3 y 6; sin `inhibit_ipv4` → falla 6. Se revierte y se anota para el PR | — | T6 | E6, criterios de éxito | ✅ en `salida`: fallan 2, 3 y 6; sin `inhibit_ipv4`: falla 6 |
| T8 | CI: pasos al final de la capa `imagen` (copiar ejemplos, `preparar.sh`, `up --wait --no-build` con `APP_PUERTO=8001`, `verificar.sh` con logs si falla, `down -v` siempre) | `.github/workflows/ci.yml` | T5 | E8 | ✅ |
| T9 | Dependabot: ecosistema `docker-compose` en `/despliegue/red-aislada`, con el mismo `ignore` de mayores | `.github/dependabot.yml` | T4 | RF-02 | ✅ |
| T10 | Documentación: sección «Despliegue con red aislada» en el README (qué protege, cómo levantarlo, cómo poner el agente propio, qué no cubre, Kubernetes/nube); enlace desde el supuesto de SPEC-0004; hoja de ruta, `context.md` y bitácora | `README.md`, `docs/specs/0004-sealed-tools-egresos/spec.md`, `docs/specs/hoja-de-ruta.md`, `.claude/context.md`, `.claude/PROGRESS.md` | T6 | E9, E10 | ✅ |
| T11 | Suite completa sin cambios (`pytest`, `npm test`) — RF-01: no se toca código | — | T1–T10 | RF-01 | ✅ 664 unitarias, 62 de frontend, gitleaks |
| T12 | CI en verde: las 5 capas en el PR, con los pasos nuevos de `imagen` | — | T8–T11 | E8, criterios de éxito | ✅ PR #19: 5 capas en verde; `verificar.sh` 10/10 en el runner (Docker 29.4) |

## Análisis
- **Ruta crítica:** T2/T3 → T4 → T5 → T6 → T8 → T12. Todo depende de que el compose y la
  verificación funcionen en local antes de llevarlos al CI.
- **En paralelo:** T1 y T3 desde el inicio; T9 apenas existe el compose; T10 en paralelo con T7–T8.
- **En secuencia por archivo compartido:** T4 toca `docker-compose.yml` solo para el comentario;
  ninguna otra tarea lo toca. T10 concentra todos los documentos.
- **Bloqueos:** T3 necesita acceso al registro de Docker Hub; T12 depende de que el runner
  `ubuntu-latest` traiga Docker ≥ 28 (la comprobación 0 lo dice si no; plan B: instalar la versión
  con el script oficial en el paso, a decidir solo si pasa).
- **Omisiones revisadas:** Git Bash convierte rutas (`/run/secrets/…`) en `docker exec`: los guiones
  exportan `MSYS_NO_PATHCONV=1`. Los `.sh` se versionan con permiso de ejecución
  (`git update-index --chmod=+x`) y fin de línea LF (`.gitattributes` si hace falta). La copia de
  los ejemplos en el CI no pisa nada: el runner parte limpio.
- **Tamaño:** T5 es la más grande (8 comprobaciones y el servidor efímero). Si crece, se separa la
  comprobación 6 en una función propia dentro del mismo archivo.
- **Riesgo de regresión:** bajo. No hay cambios de código (T11 lo confirma) y los pasos del CI van
  después de los existentes, con `down -v` siempre, así que no alteran las verificaciones previas.
