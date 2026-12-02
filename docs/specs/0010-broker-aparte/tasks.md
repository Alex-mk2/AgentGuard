# SPEC-0010 — Tareas

> Spec: [spec.md](spec.md) · Plan: [plan.md](plan.md). Se marcan al terminarlas.

## Base (sin cambio visible: el modo integrado sigue igual)
- [x] **T1** `secretos/config.py`: sección opcional `broker.max_por_minuto` (1–10 000, 120 por
  defecto). `core/config.py`: `secretos_broker_url`. `arranque.py`: `AGENTGUARD_BROKER_TOKEN` en
  `SENSIBLES`, y `principal(fabrica, puerto)` con el `argv` del reinicio según la fábrica (P-07).
- [x] **T2** `secretos/ejecutor.py`: `Ejecutor` + `EjecutorLocal` con el código de hoy (fuente,
  `construir`, envío y limpieza). `SecretBroker` delega en él. Todas las pruebas siguen verdes (P-01).
- [x] **T3** `egresos`: `FiltroSecretos` (P-03). `Salida.revisar` consulta el filtro si lo hay;
  `Salida.limpiar_respuesta` reemplaza el uso directo de `dlp.sensibles` en `web.py`.
- [x] **T4** `egresos/interno.py`: `ClienteInterno` (P-05). La prueba de `httpx` acepta
  `salida.py` e `interno.py`.

## El proceso del broker (depende de T1–T4)
- [x] **T5** `app/secretos/canal.py` (protocolo y token) y `app/broker/limite.py`: token de 32 o más caracteres comparado en tiempo
  constante; ventana deslizante con dos cupos (acciones y filtro) (E9, E11, P-06).
- [x] **T6** `app/broker/servicio.py` y `__main__.py`: `crear_app_broker` con las rutas de P-04,
  `TopePeticion`, modelos estrictos y auditoría propia (E1, E3, E8, E12, E13, E13b, E14).

## El proceso principal en modo aparte (depende de T5–T6)
- [x] **T7** `secretos/remoto.py`: `EjecutorRemoto` (también `Dependencia`) y `FiltroRemoto`, que
  traducen los códigos del broker a los errores de hoy; broker caído → `503` sin URL (E5, E6, E7).
- [x] **T8** `main.py`: con `SECRETOS_BROKER_URL` arma los remotos; E2 (retira los secretos y
  avisa) y prueba de que no queda ningún `SecretStr` alcanzable (RF-02).
- [x] **T9** `/secretos/estado`: `modo`, `broker`, avisos de E2 y E4, configuraciones que no
  coinciden, secretos según el broker (P-08, E17).

## Pruebas (depende de T8)
- [x] **T10** Fixture de los dos modos (P-10) en las pruebas de SPEC-0003, 0004, 0005, 0006 y
  0007 que ejecutan acciones o egreso web (RF-05).
- [x] **T11** `test_spec0010_*`: protocolo, token, límite, proceso principal hostil, E2, E6, E13,
  E13b y la arquitectura (nadie importa `app.broker`).

## Frontend
- [x] **T12** `secretos.ts` (con prueba) y `Secretos.tsx`: modo, broker alcanzable y aviso del
  modo integrado (E4, E17).

## Despliegue (depende de T6)
- [x] **T13** `docker-compose.yml`: servicio `broker`; `.env.broker.example`, `.gitignore`,
  `.env.example` (P-09).
- [x] **T14** `red-aislada`: red `secretos`, servicio `broker`, `preparar.sh` (token) y
  `verificar.sh` con los chequeos de E16.
- [x] **T15** CI, capa `imagen`: arranca `python -m app.broker`, comprueba su `/health` y que no
  arranca sin token.

## Cierre
- [x] **T16** Docs: README (módulo 2 y arquitectura), `context.md`, hoja de ruta (fila 4 hecha y
  HTTPS/mTLS en «Para más adelante»), `PROGRESS.md` (con la corrección de #26 y del contador).
- [x] **T17** Las 5 capas en local.
  Resultado (2026-12-02): `backend-tests` (ruff, mypy en 136 archivos, pip-audit y bandit sin
  hallazgos; pytest 986 ok y 5 omitidas), `frontend` (0 vulnerabilidades, 72/72 y build),
  `integracion` (24 ok contra `postgres:16.16`), `imagen` (build y Trivy 0 HIGH/CRITICAL; arranque,
  broker y red aislada cubiertos por T18) y `gitleaks` (35 commits, sin fugas).
- [x] **T18** Validación manual guiada (la corre Alex): `verificar.sh`, secreto conocido contra
  httpbin real buscado en el contenedor `app` y latencia con y sin broker.
  Resultado (2026-12-02, Docker 29.8.2): `verificar.sh` 16/16; el valor de `demo_token` no está en
  `app` (0 en `environ`, `cmdline` y `/tmp`; memoria no legible); salto `app → broker` p50 1,12 ms y
  p95 1,58 ms contra 0,87 ms sin salto (criterio < 20 ms).
