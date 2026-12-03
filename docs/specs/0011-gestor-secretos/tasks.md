# SPEC-0011 — Tareas

> Spec: [spec.md](spec.md) · Plan: [plan.md](plan.md). Se marcan al terminarlas.

## Base (sin cambio visible: la fuente de entorno sigue igual)
- [x] **T1** `egresos/interno.py`: `ClienteInterno` con cabeceras por petición, `variable` en los
  errores de `validar_url`, `https` obligatorio con `solo_https` (salvo `localhost` o permiso),
  tope y CA configurables. El constructor de hoy sigue valiendo (P-02).
- [x] **T2** `arranque.py`: `AGENTGUARD_VAULT_ROLE_ID` y `AGENTGUARD_VAULT_SECRET_ID` en
  `SENSIBLES` (P-04).
- [x] **T3** `secretos/config_vault.py`: modelo estricto de `SECRETOS_VAULT_CONFIG` y
  `cargar_vault` con errores sin valores (P-03).

## La fuente (depende de T1–T3)
- [x] **T4** `secretos/vault.py`: `FuenteVault` — login AppRole, lectura KV v2, caché con `ttl_s`,
  lectura única concurrente, espera de 5 s tras una falla, `version`, `en_cache`, estado (P-01).
- [x] **T5** `FuenteVault`: tarea de renovación (2/3 de la vida, re-login, espera creciente hasta
  60 s, `403` que despierta el login) (P-04).
- [x] **T6** `secretos/ejecutor.py` y `fuentes.py`: `FuenteRotativa` y `formas()` que suma
  variantes cuando cambia la versión, leyendo solo la caché (P-05).

## El broker (depende de T4–T6)
- [x] **T7** `broker/servicio.py`: `SECRETOS_FUENTE`, `SECRETOS_VAULT_CONFIG`, E1 (retira y avisa
  los `AGENTGUARD_SECRETO_*`), `iniciar`/`cerrar` en el ciclo de vida y configuración inválida sin
  caer al entorno (P-03).
- [x] **T8** `canal.py`, `/estado` del broker y `/api/v1/secretos/estado`: campo `fuente` (P-06).

## Pruebas (depende de T7–T8)
- [x] **T9** `tests/vault_util.py` (gestor falso) y `test_spec0011_*`: todos los casos de la
  validación del plan, E4 incluido. 69 pruebas nuevas; 1055 en total en verde.

## Frontend
- [x] **T10** `secretos.ts` (con prueba) y `Secretos.tsx`: fuente, gestor alcanzable, últimas
  lecturas y no leídos (E11).

## Despliegue
- [x] **T11** `config/vault.ejemplo.json`, `despliegue/openbao/iniciar.sh`, servicio `openbao` en
  `docker-compose.override.ejemplo.yml`, `.gitignore` y `.env.broker.example` (E13).
- [x] **T12** `red-aislada`: `gestor.yml` (OpenBao, red `gestor` y el broker en modo `vault`) y
  chequeos en `verificar.sh` (E14). Ajuste al plan: un archivo que se suma con `-f` en vez de un
  perfil, porque además cambia el entorno del broker, y un perfil no puede hacerlo.

## Cierre
- [x] **T13** Docs: README, `context.md`, hoja de ruta, `PROGRESS.md`.
- [x] **T14** Las 5 capas en local.
  Resultado (2026-12-02): `backend-tests` en Linux con Python 3.13 (ruff, mypy en 142 archivos,
  pip-audit y bandit sin hallazgos; pytest 1056 ok y 4 omitidas), `frontend` (0 vulnerabilidades,
  75/75 y build), `integracion` (24 ok contra `postgres:16.16`), `imagen` (build, Trivy 0
  HIGH/CRITICAL con arreglo; el broker no arranca sin token y con `SECRETOS_FUENTE=vault` sin
  configuración arranca sin secretos, sin el valor del entorno en el log; `verificar.sh` 16/16 y el
  gestor omitido, como en el CI) y `gitleaks` (los 35 archivos de la rama, sin fugas).
- [x] **T15** Validación manual guiada (la corre Alex): OpenBao, rotación sin reiniciar, gestor
  caído, latencia y red aislada con `gestor.yml`.
  Resultado (2026-12-03, OpenBao 2.7.3 en modo dev, red aislada con `gestor.yml`): `verificar.sh`
  21/21 (los 16 de siempre y 5 del gestor: agente y app ni resuelven `openbao`, el broker llega, modo
  `vault` y el `secret_id` fuera de los logs). `/estado`: fuente `vault`, alcanzable, `demo_token`
  leído del gestor y el del entorno en `ignorados` (E1); la acción, 200. Lectura KV: p50 4,26 ms y
  p95 4,96 ms (criterio < 50 ms). Rotación: con el secreto borrado del gestor, 200 desde la caché
  hasta que venció (300 s) y luego 503; puesto de nuevo, 200 a los 6 s con una lectura nueva, sin
  reiniciar el broker. Gestor en pausa: 200 mientras duró la caché, 503 al vencer, `alcanzable:
  false`, «el gestor no responde» y `secretos` vacío (nunca un valor vencido, D-03); al reanudarlo,
  200 y `alcanzable: true` sin reiniciar.
