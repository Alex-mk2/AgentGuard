# SPEC-0008 — Plan técnico

> Estado: **aprobado** (Alex, 2026-11-30) · Autor: Alex · Fecha: 2026-11-30 · Spec: [spec.md](spec.md)

## Contexto técnico
- Docker Engine ≥ 28 y Compose v2 (en el equipo de Alex: 29.8 y v5.6; en `ubuntu-latest`, el que
  traiga el runner: la verificación lo imprime y falla si es < 28).
- Sin código nuevo en `backend/` ni `frontend/` (RF-01). Todo es un compose, dos guiones de shell,
  un paso del CI y documentación.
- Comprobado antes de planificar, en Docker 29.8:

  | Prueba desde una red `internal` | Sin `inhibit_ipv4` | Con `inhibit_ipv4` |
  |---|---|---|
  | DNS de `example.com` | falla (timeout) | falla |
  | TCP a `1.1.1.1:443` | falla (sin ruta) | falla |
  | `169.254.169.254:80` | falla | falla |
  | Servicio del host en `0.0.0.0`, por la IP del gateway | **responde `200`** | falla |
  | Servicio del host, por `docker0` (`172.17.0.1`) | falla | falla |
  | Otro contenedor de la misma red, por nombre | responde | responde |

  De ahí D-04.

## Estructura
```
despliegue/red-aislada/
  compose.yml     # agente + app + db, tres redes (D-03 de la spec: autocontenido)
  preparar.sh     # genera los secretos al azar si no existen (idempotente)
  verificar.sh    # las comprobaciones E6 y E7; la usan el CI y quien lo despliega
  secretos/       # generado por preparar.sh; ignorado por git
.github/workflows/ci.yml     # capa `imagen`: pasos nuevos al final
.github/dependabot.yml       # ecosistema docker-compose para este directorio
.gitignore                   # despliegue/red-aislada/secretos/
README.md, docs/specs/0004-…/spec.md, docs/specs/hoja-de-ruta.md, .claude/context.md
```

## Decisiones
- **D-04 — Redes internas con `com.docker.network.bridge.inhibit_ipv4: "true"`.** `internal: true`
  quita la ruta a Internet, pero el host conserva una IP en el bridge y el agente le llega por
  ahí (tabla de arriba). Un proxy, un servidor de desarrollo o un Postgres del host en `0.0.0.0`
  serían una salida. Con la opción, el bridge queda sin IP en el host: los contenedores se ven
  entre sí y nada más. Alternativas descartadas: reglas de `iptables` en el host (no viajan con el
  compose y dependen del host) y fijar una subred para filtrar por ella (choca con las redes del
  usuario). Costo: Docker ≥ 28 (RF-06).
- **D-05 — Secretos por archivo, generados al azar.** `preparar.sh` crea en `secretos/` (archivos
  644 en un directorio 700: los contenedores corren con otros usuarios —Postgres 999, AgentGuard
  65532, curl 100— y leen el archivo montado; el 700 impide leerlos a otros usuarios del host) el token de administración, el del agente `demo`, la contraseña de Postgres y la
  `DATABASE_URL` armada con ella. El compose los entrega como `secrets:` y AgentGuard los lee con
  `<VARIABLE>_FILE` (fix/entorno-secretos); Postgres con `POSTGRES_PASSWORD_FILE`. Nada de esto
  aparece en `docker inspect` ni en el compose (RF-03). Si un archivo ya existe no se pisa, así un
  token entregado al agente no cambia al volver a correrlo. Los secretos de terceros
  (`AGENTGUARD_SECRETO_<NOMBRE>_FILE`) se agregan igual; el compose trae uno comentado.
- **D-06 — La imagen de AgentGuard se construye desde la raíz** (`build: ../..`, `image: agentguard`):
  en local `docker compose … up --build` la construye; en el CI se reutiliza la que ya construyó y
  escaneó la capa `imagen`.
- **D-07 — Configuración desde `config/`** como el override de ejemplo: monta
  `../../config/acciones.json` y `../../config/egresos.json` (los locales, ignorados por git). El CI
  los copia de los `*.ejemplo.json`. Sin `egresos.json` AgentGuard no deja salir nada (SPEC-0004
  D-01), así que el despliegue falla cerrado si falta.
- **D-08 — Proyecto con nombre propio** (`name: agentguard-aislado`): no comparte contenedores,
  redes ni el volumen de datos con el compose de desarrollo, y se pueden levantar los dos.

## `compose.yml` (forma)
```yaml
name: agentguard-aislado
services:
  agente:
    image: curlimages/curl:8.17.0@sha256:935d9100…   # D-01: lugar para el runtime propio
    entrypoint: ["sleep", "infinity"]
    networks: [agente]                               # solo esta red (E2)
    secrets: [agente_demo]                           # su token, para hablar con AgentGuard
    read_only: true · cap_drop: [ALL] · security_opt: [no-new-privileges:true]   # E5; usuario curl_user
  app:
    build: ../.. · image: agentguard
    networks:
      agente: { aliases: [agentguard] }              # E3: http://agentguard:8000
      datos: {}
      salida: {}
    ports: ["127.0.0.1:${APP_PUERTO:-8000}:8000"]    # E4: el dashboard, solo en el host
    environment: *_FILE, SECRETOS_CONFIG, EGRESOS_CONFIG (+ INYECCION/APROBACION comentados)
    secrets: [admin_token, agente_demo, database_url]
    volumes: ../../config/{acciones,egresos}.json:ro
    read_only, tmpfs /tmp, cap_drop ALL, no-new-privileges        # SPEC-0003 E17
    healthcheck: python -c urllib.request.urlopen(…/api/v1/health)  # distroless: sin curl
    depends_on: db healthy
  db:
    image: postgres:16.16@sha256:…                   # mismo tag que desarrollo, fijado por digest
    networks: [datos] · sin ports                    # D-02 de la spec
    environment: POSTGRES_PASSWORD_FILE · secrets: [db_password] · volumes: datos · healthcheck
networks:
  agente: { internal: true, driver_opts: { com.docker.network.bridge.inhibit_ipv4: "true" } }
  datos:  { internal: true, driver_opts: { com.docker.network.bridge.inhibit_ipv4: "true" } }
  salida: {}
secrets: admin_token, agente_demo, db_password, database_url → file: ./secretos/<nombre>
volumes: { datos: {} }
```
`agente` no tiene `ports`, ni `extra_hosts`, ni `network_mode`: cualquiera de esas cosas debería
hacer fallar la verificación (las que abren salida) o es innecesaria (`ports`).

## `verificar.sh` (contrato)
Bash con `set -euo pipefail`, corre en el host (Linux del CI o Git Bash con
`MSYS_NO_PATHCONV=1`). Recibe el compose por su ruta; imprime una línea `ok`/`FALLA` por
comprobación y sale con 1 si alguna falla (corre todas antes de salir, para ver el cuadro entero).

| # | Comprobación | Cómo | Pasa si |
|---|---|---|---|
| 0 | Docker ≥ 28 | `docker version --format` | versión mayor ≥ 28 |
| 1 | Llega a AgentGuard (E6.1) | `exec agente curl http://agentguard:8000/api/v1/health` | `200` |
| 1b | Con su token (E3) | `exec agente curl -H @/run/secrets/…` a `GET /api/v1/secretos/herramientas` | `200` |
| 2 | Sin DNS externo (E6.2) | `exec agente getent hosts example.com` | sale con 2 (no lo encontró) |
| 3 | Sin Internet (E6.3) | `exec agente curl -m 5 https://1.1.1.1` | sin respuesta (`000`) |
| 4 | Sin metadatos (E6.4) | `exec agente curl -m 5 http://169.254.169.254/` | `000` |
| 5 | Sin base (E6.5) | `exec agente getent hosts db` | sale con 2 |
| 6 | Sin host (E6.6) | servidor efímero en el host (`docker run --network host` con la imagen `agentguard` y `python -m http.server` en `0.0.0.0` y un puerto libre); control positivo (la sonda responde en el host); desde el agente, al gateway de **cada** red en la que esté (o la primera IP de la subred si Docker no informa uno) y a `host.docker.internal` | `000` en todas |
| 7 | AgentGuard sí sale (E7) | `exec app python -c "socket.getaddrinfo('example.com', 443)"` | resuelve |

- La cabecera con el token se arma **dentro** del contenedor del agente desde el archivo del
  secreto (`-H @archivo` no sirve tal cual: el archivo tiene solo el token). Se usa `sh -c` del
  contenedor de curl, con el valor nunca en la línea de comandos del host ni en el log.
- El servidor efímero de la comprobación 6 se borra siempre (`trap`), y la subred se lee con
  `docker network inspect`.
- La 7 es la que impide que todo pase solo porque la máquina no tiene red.
- Ajustes al implementar: en una red `internal` el DNS de Docker agota el tiempo en vez de responder
  «no existe», y un curl agotado no distingue «no resolvió» de «conectó y calló» (Postgres): los
  nombres se prueban con `getent`. La 6 recorre todas las redes del agente porque, si se lo suma a
  `salida`, el host responde por el gateway de esa red (visto en la prueba negativa).

## CI (capa `imagen`)
Al final del job, después de «Sirve el frontend y la API», sin job nuevo (la protección de `main`
exige exactamente las 5 capas):
1. **Despliegue con red aislada**: copia `config/acciones.ejemplo.json` y `egresos.ejemplo.json` a
   `config/`, corre `preparar.sh`, `docker compose -f despliegue/red-aislada/compose.yml up -d
   --wait --no-build` con `APP_PUERTO=8001` (el 8000 lo usa el contenedor del paso anterior).
2. **Verificar el aislamiento**: `verificar.sh`. Si falla, `docker compose logs` y salida con 1.
3. Siempre: `docker compose down -v`.

Costo estimado: ~30–40 s más (Postgres y curl se descargan; la imagen ya está).

## Dependabot
Nuevo ecosistema `docker-compose` con `directory: /despliegue/red-aislada`: propone los digests
nuevos de `curlimages/curl` y `postgres` (RF-02), con el mismo `ignore` de mayores que `docker`.

## Riesgos
| Categoría | Riesgo | Mitigación |
|---|---|---|
| Seguridad | Docker < 28 ignora o rechaza `inhibit_ipv4` y el agente vuelve a ver el host | Comprobaciones 0 y 6 |
| Seguridad | Alguien suma al agente a `salida` o le pone `network_mode: host` | Comprobaciones 2–6 lo detectan en el CI; el README lo advierte |
| Seguridad | Los secretos generados quedan legibles en el disco del host | `600`/`700`, ignorados por git; mismo modelo que los *secrets* de Compose |
| Técnico | El runner cambia de versión de Docker y la comprobación 2 da otro código de salida | Se acepta cualquier fallo sin respuesta HTTP (`000`), no un código exacto |
| Técnico | Docker Desktop (Windows/Mac) y Linux difieren en `host.docker.internal` | Se comprueba en los dos (local y CI) |
| Rendimiento | El job `imagen` tarda más | ~40 s; dentro del `timeout-minutes: 15` |
| Mantenibilidad | El servicio `app` se duplica entre los dos compose | Comentario en ambos que remite al otro |

## Validación
- **Local (Windows, Docker Desktop 29.8):** `preparar.sh`, `up --build --wait`, `verificar.sh` → 8/8.
- **Negativa, una vez a mano:** sumar `salida` a las redes del agente → fallan 2, 3 y 6; quitar
  `inhibit_ipv4` → falla 6. Se vuelve atrás y se anota el resultado en el PR.
- **CI:** la capa `imagen` en verde con los pasos nuevos; las otras 4 sin cambios.
- **Docs:** el README se lee de punta a punta y los enlaces resuelven.
