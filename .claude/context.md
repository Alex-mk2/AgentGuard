# AgentGuard — Contexto técnico

> Resumen estable del proyecto: arquitectura, reglas de código y forma de trabajo. El estado del
> trabajo en curso vive en `PROGRESS.md`; la estructura del código, en `graphify query`.

## 1. Qué es
AgentGuard es un **proxy/middleware de seguridad que protege agentes de IA en tiempo de ejecución**,
con enfoque Zero Trust y alineado con el **Secure AI Framework (SAIF)** de Google. Con los agentes,
la superficie de ataque ya no es solo datos, nube, API e infraestructura: también lo es el propio
modelo, que puede ser manipulado por el contenido que lee y usar sus herramientas en contra de quien
lo despliega.

El riesgo central que ataca es la **Tríada Letal**: un agente que a la vez (1) lee **datos privados**,
(2) ingiere **contenido no confiable** (web, correos, documentos) y (3) tiene **salida externa**
(webhooks, APIs) puede ser llevado por una inyección de prompt a exfiltrar esos datos. AgentGuard
rompe la tríada en cada punto en vez de confiar en que el modelo se porte bien.

**Fuera de alcance:** la postura de infraestructura cloud, redes y SDLC. Eso es de OptiVeil v2, un
proyecto separado; no se mezclan.

### Los 5 módulos
| # | Módulo | Paquete | Qué hace |
|---|---|---|---|
| 1 | Detector de la Tríada Letal ✅ | `app/triada` | Analiza el manifiesto de herramientas de un agente y alerta como crítico si combina datos privados + contenido no confiable + salida de red sin control de egresos. `POST /api/v1/triada/analisis`, pantalla `/modulos/triada` (SPEC-0002). |
| 2 | Secret Broker ✅ | `app/secretos` | El LLM pide ejecutar una acción y el intermediario inyecta la API key o el token desde un vault en memoria al ejecutarla. **El secreto nunca entra en la ventana de contexto del modelo.** `POST /api/v1/secretos/acciones/{accion}`, `GET /api/v1/secretos/estado`, pantalla `/modulos/secretos` (SPEC-0003). Desde SPEC-0010 las credenciales viven en su propio contenedor (`app/broker`). |
| 3 | Sealed Tools y control de egresos (DLP) ✅ | `app/egresos` | Única salida de red: allowlist global, DLP determinista y solo IP públicas (conexión a la IP verificada). Herramientas selladas sin credencial y catálogo MCP del agente (`GET /api/v1/secretos/herramientas`); egreso web `POST /api/v1/egresos/peticion`; `GET /api/v1/egresos/estado`, pantalla `/modulos/egresos` (SPEC-0004). |
| 4 | Contención de prompt injection y rogue actions ✅ | `app/inyeccion` | Una sesión que ingirió contenido no confiable (web, respuesta de una acción, memoria, otro agente) queda contaminada y pierde las acciones con efecto, se detecte o no la inyección. Inspección determinista (invisibles, frases, rol, herramienta, HTML oculto) y envoltorio. Sesiones por `X-AgentGuard-Sesion`; `POST /api/v1/inyeccion/sesiones`, `/inspeccion`, `GET /estado`, pantalla `/modulos/inyeccion` (SPEC-0005). El sandbox de ejecución de código va en una spec propia (D-03). |
| 5 | Human-in-the-Loop Gate ✅ | `app/aprobacion` (+ `app/firma`, SPEC-0014/0015) | Pausa toda acción `aprobacion: siempre` (irreversible o del plano de control del destino) y toda acción con efecto de una sesión contaminada (`si_contaminada`, por defecto): `202` con una solicitud, decisión en el dashboard y reintento con `X-AgentGuard-Aprobacion`. El boleto vale una vez y solo para esa huella; si nadie decide, vence y se niega. Aviso opcional por webhook (una acción del broker, sin parámetros; con `url_dashboard` lleva un enlace a la solicitud, SPEC-0021). Con la segunda opinión, cada solicitud nueva trae marcas del modelo para quien decide (SPEC-0022). La bandeja se actualiza sola sin quitar, reordenar ni encoger tarjetas (`frontend/src/bandeja.ts`; el ciclo, `cicloBandeja.ts`; SPEC-0025). Nada que llegue solo puede mover un botón: lo que se agregue a una tarjeta reserva su sitio desde el principio. `GET/POST /api/v1/aprobacion/solicitudes…`, `GET /estado`, pantalla `/modulos/aprobacion` (SPEC-0006). |

**Identidad de las personas** (`app/identidad`, SPEC-0009): cada persona entra al dashboard con
su cuenta (`lector` o `aprobador`), sesión por cookie `__Host-agentguard` y su usuario en cada
decisión. Las rutas administrativas usan `Depends(lector)` o `Depends(aprobador)`, que además exige
`X-AgentGuard-CSRF` en las escrituras. Cuentas por CLI: `python -m app.identidad`. Ya no hay token de
administración (D-02). Lo que el dashboard consulta solo (contador y bandeja) lleva
`X-AgentGuard-Automatica: 1` y no cuenta como uso de la sesión, que así vence también con la
pestaña abierta (SPEC-0025). Un sondeo nuevo usa `consultaAutomatica` del cliente REST.

**Historial de auditoría** (`app/auditoria`, SPEC-0023): un handler puesto en los loggers de
auditoría y en el de identidad (`AUDITADOS`, `core/registro.py`) convierte cada línea en un evento,
agrupa en memoria lo repetido y lo guarda por lotes en `eventos_auditoria` (migración 007), sin
hacer esperar a quien audita. Es para mirar: nada decide con él y los agentes no lo leen. Un logger
de auditoría nuevo se agrega a `AUDITADOS` (lo exige una prueba) y lleva sus datos en
`extra={"auditoria": {…}}` o como JSON en el mensaje. El log del broker queda fuera.
`GET /api/v1/auditoria/eventos…` y `/estado`, pantalla `/historial`.

**Servidor MCP** (`app/mcp`, SPEC-0007): `POST /api/v1/mcp` (JSON-RPC, Streamable HTTP solo JSON)
deja que cualquier cliente MCP use AgentGuard con el token del agente. Solo traduce: `tools/call`
entra por el broker o el egreso web; una sesión MCP es una sesión de contención, y la aprobación
se consume por huella (la misma llamada, una vez) en vez de por cabecera. `MCP_ORIGENES` acota el
`Origin`; `GET /api/v1/mcp/estado`.

Origen: evento de Deloitte y charlas de Google Cloud sobre Securing AI (2026-11). La lámina «Cómo
podemos proteger la AI» divide la defensa en aplicación, datos, modelo e infraestructura;
AgentGuard construye equivalentes propios de los controles de aplicación, datos y modelo en vez de
usar los productos de Google Cloud.

## 2. Arquitectura: monolito
- **Un repo, una imagen.** El backend FastAPI expone la API en `/api/v1/*` y sirve el
  build estático de React (`frontend/dist`) en el resto de las rutas. Se despliega como una sola
  imagen Docker (`Dockerfile` en la raíz, multi-etapa: Node construye, Python sirve).
- **Broker aparte (SPEC-0010):** la misma imagen corre en un segundo contenedor con
  `python -m app.broker`, y **solo ahí viven las credenciales de terceros**. Con
  `SECRETOS_BROKER_URL`, el proceso principal no carga ningún secreto: le pide cada acción al broker
  (`EjecutorRemoto`) y le pregunta por los secretos para el DLP y la limpieza (`FiltroRemoto`).
  - **El broker no confía en el principal:** recibe solo `{agente, parametros}`, revalida con su
    `SECRETOS_CONFIG` y sale por su propia `Salida`.
  - **Acceso:** exige `AGENTGUARD_BROKER_TOKEN` (32 o más caracteres) y tiene un límite global por
    minuto.
  - **Modo integrado:** sin la URL, el código de siempre (`EjecutorLocal`), solo para desarrollo y
    pruebas, con un aviso permanente.
  - **Pruebas:** las de acciones y egreso web corren en los dos modos (fixture `modo_broker`,
    `tests/broker_util.py`, el broker montado en `ASGITransport`).
- **TLS mutuo en el canal (SPEC-0016):** `app/pki` emite (`python -m app.pki emitir`) y recarga
  los certificados. `ContextoRotativo` es un `SSLContext` fijo cuyo `wrap_bio` delega en el vigente
  (relee los archivos cada 30 s como mucho; uno que no sirve no reemplaza al anterior) y exige el uso
  extendido en `do_handshake`. Configuración completa o nada: a medias, el broker no arranca y `app`
  responde `503`. En `http` el broker solo vale en `localhost` o un nombre sin puntos. uvicorn aplica
  un TLS por servidor: `servir_escuchas` levanta uno por contexto (canal, página opcional) y, con
  TLS mutuo, la salud va aparte en `127.0.0.1:8003`. El estado y sus vencimientos salen en
  `/secretos/estado` (`canal`), nunca rutas ni claves. `docker-compose.yml` sigue en claro, con
  aviso; la red aislada y el override de ejemplo van con TLS. Pruebas con `tests/tls_util.py`.
- **Gestor de secretos (SPEC-0011):** con `SECRETOS_FUENTE=vault` el broker lee los secretos de
  Vault u OpenBao (`FuenteVault`, `app/secretos/vault.py`): KV v2, AppRole
  (`AGENTGUARD_VAULT_ROLE_ID`/`_SECRET_ID`, sensibles en el arranque) y token que se renueva en una
  tarea de fondo. Caché por secreto de `ttl_s`; vencida y con el gestor caído, `503` (nunca un valor
  vencido, D-03). Cada valor nuevo suma sus variantes al DLP y ninguna se quita (`FuenteRotativa`).
  `SECRETOS_VAULT_CONFIG` lo monta solo el broker; con la fuente `vault` inválida, el broker queda
  sin secretos y nunca cae al entorno. El canal es `ClienteInterno` (https salvo `localhost` o
  `SECRETOS_HTTP_LOCAL`). Pruebas con `tests/vault_util.py` (gestor falso y reloj falso).
- **Módulos por dominio dentro de `backend/app/`**, no por capa técnica. Un módulo no importa el
  interior de otro: se llaman por sus funciones públicas. Así, si algún día hace falta separar un
  servicio, el corte ya está hecho.
- **Una sola base: PostgreSQL.** Migraciones numeradas `NNN_nombre.sql` en `backend/db/postgres/`;
  un archivo ya aplicado no se edita, cada cambio va en uno nuevo. Las aplica la app
  (`app/base/migraciones.py`, con candado advisory) al arrancar o, si la base estaba caída, antes de
  la primera consulta. Los módulos consultan con `ConexionPostgres.fetch/fetchrow/execute`.
- `GET /api/v1/health` no consulta la base: una base caída no debe reiniciar el contenedor.
  `GET /api/v1/health/dependencias` sí, con 2 s de timeout (SPEC-0001 D-01).
- **Solo `app/base` importa `asyncpg`.** Todo módulo que use un driver traduce sus errores de
  conexión a `ServicioNoDisponible` (`503`); `core` y `main` no conocen drivers. Lo verifica
  `test_spec0001_arquitectura.py`.
- **Errores:** `{"detail": ...}`; base caída → `503` (reintentable); bug → `500` con `id_error`, traza
  solo en el log (SPEC-0001 D-02). El log de acceso no registra IP ni query string, y los
  loggers `httpx` y `httpcore` van en WARNING: en INFO escriben la URL saliente con su query.
- Cada módulo agrega su router en `crear_app()` bajo `/api/v1`, **antes** del montaje del frontend,
  y exporta desde su `__init__.py` solo lo público (`app/triada` es el patrón).
- **Tope global de 1 MB por petición** (`core/tope.py`, `413`). Lo que viene de un agente o de un
  manifiesto es entrada hostil: límites de cantidad y profundidad en los modelos, y los errores
  `422` nunca reflejan el valor recibido (`include_input=False`).
- **Red saliente solo en `app/egresos/salida.py`** (con `interno.py`, el canal fijo al broker
  aparte, los únicos que importan `httpx`; lo verifica `test_spec0003_httpx_solo_en_el_ejecutor`).
  Orden fijo: allowlist → DLP sobre
  `PeticionSaliente.del_agente` → DNS con todas las IP públicas → conexión a la IP verificada
  (`sni_hostname`) → sin redirecciones, sin proxies del entorno, tope de 1 MB descomprimido. **Sin
  `EGRESOS_CONFIG` no sale nada** (SPEC-0004 D-01). Las pruebas simulan las APIs con `MockTransport`
  y el DNS con `ResolutorFalso` (`tests/egresos_util.py`).
  Todo lo que sale lleva un único User-Agent con contacto, lo pone la salida (nadie más):
  `AgentGuard/<versión> (+https://github.com/Alex-mk2/AgentGuard)`, reemplazable con
  `AGENTGUARD_USER_AGENT` (ASCII imprimible, máx. 200; si no, el de por defecto).
- **Dependencias en un solo sentido:** `secretos → {egresos, inyeccion, aprobacion}`,
  `egresos → {inyeccion, aprobacion}`, `aprobacion → {agentes, base, inyeccion}`,
  `inyeccion → {agentes, base}`, `mcp → {secretos, egresos, inyeccion, aprobacion, agentes}` (nadie importa
  `mcp`); `broker → {secretos, egresos}` (nadie importa `app.broker`; `test_spec0010_principal`);
  `identidad → base` y la usan las rutas de los módulos; `auditoria → {base, core}` y solo la usan
  `main.py` e `identidad/__main__.py`; `{triada, inyeccion} → opinion`;
  `{broker, secretos, aprobacion} → firma`; `{broker, secretos} → pki`; `app/agentes`
  (identidad, tokens, límite por minuto), `app/opinion`, `app/firma` y `app/pki` no importan ningún
  módulo. `inyeccion` avisa a `aprobacion` por un callback (`Contencion.al_cerrar`). Desde otro módulo se importa solo `app.<modulo>`, nunca su interior
  (`test_spec0004_sistema.py`).
- **Contención (SPEC-0005):** el broker y el egreso web llaman a `Contencion` en orden fijo:
  sesión (`409` si es desconocida, falla cerrado) → autorizar (antes del límite y del envío) →
  enviar → ingerir la respuesta (contamina por origen e inspecciona).
- **Sesiones en Postgres (SPEC-0017):** las sesiones de contención (implícita, explícita y MCP, que es
  una con `version_mcp`) viven en la tabla `sesiones_contencion` (`app/inyeccion/almacen.py`) y se
  leen en cada petición, sin caché: un reinicio no las limpia. Se guarda el SHA-256 del id (`clave`)
  y la `huella` con que la aprobación ata un boleto a la sesión. El vencimiento usa la hora de pared y
  un barrido lazy (como mucho cada minuto) retira las vencidas y avisa a `aprobacion`; los topes se
  cuentan en la base. **Con la base caída todo lo que pasa por la contención responde `503`** (D-01;
  `/health` no cambia); si falla tras enviar una acción, el contenido no se entrega y la respuesta es
  `424` (D-02, `Contencion.ingerir_respuesta`). El almacén en memoria existe solo en pruebas
  (`tests/dobles/sesiones.py`; `crear_app(sesiones=…)`). `inyeccion → {agentes, base, core, opinion}`.
- **Aprobación (SPEC-0006):** si la acción la pide, tras validar todo: `salida.revisar` (allowlist +
  DLP sin enviar) → `Puerta.exigir` (sin boleto `202`, boleto válido sigue, si no `403`) → enviar.
  Sin almacén, con base caída o `APROBACION_CONFIG` inválido, nunca se ejecuta (`403`/`503`). Sin `INYECCION_CONFIG`
  valen los valores por defecto: la contención no depende de que alguien la active.
- **Aprobación verificada por el broker (SPEC-0014):** con `APROBADORES_CONFIG` (montado solo en
  el broker), toda acción `siempre` exige además la firma WebAuthn (passkey) de un aprobador del
  archivo sobre `desafio = SHA-256({huella, agente, solicitud, vence})`; sin ella, `403` con
  `codigo: "aprobacion"` aunque el boleto sea válido. Orden en el broker: parámetros → firma →
  ejecutar. Un archivo inválido niega toda `siempre`. `app/firma` verifica (solo él y
  `app/pki` importan `cryptography`) y no importa módulos. En modo integrado no aplica.
- **La firma se hace en la página del broker (SPEC-0015):** el broker sirve el canal en el 8001
  (token, nunca publicado) y una página para personas en el 8002 (`FIRMA_PUERTO`, publicada solo en
  `127.0.0.1`); un `Despacho` reparte por puerto local. El principal **anuncia** cada solicitud
  `siempre` (`{solicitud, agente, accion, parametros, vence}`); el broker la valida con su propia
  configuración y la muestra en `/firmar#<id>` tal como la ejecutará. La persona firma ahí
  (WebAuthn contra `origenes_pagina`, nunca el origen del dashboard), y aprobar le pregunta al
  broker quién firmó (`409` `sin_firma` u `otro_firmante`; negar no pregunta). Ejecutar manda solo
  el id: el broker usa la firma guardada, una vez. Anuncios y firmas viven en memoria del broker
  (`app/firma/anuncios.py`, con topes); un reinicio los pierde y el reintento del agente vuelve a
  anunciar. El registro de passkeys también es de la página (`/registro`): el broker calcula el
  bloque para `APROBADORES_CONFIG` y no guarda nada; la base ya no tiene `passkeys` ni la firma
  (migración 004). La página es otro build sin React (`frontend/firma.html`,
  `src/firma/principal.ts` con `textContent`, `vite.firma.config.ts` → `dist-firma`), con CSP sin
  nada en línea y `frame-ancestors 'none'`. El dashboard solo enlaza (`TuPasskey.tsx`, el botón
  «Revisar y firmar en el broker»).
- **Secretos de terceros** (SPEC-0003): por variables de entorno o `<VARIABLE>_FILE`, se retiran de
  `os.environ` al leerlos y nunca aparecen en logs, errores, `repr` ni respuestas. `app.arranque`
  se vuelve a ejecutar sin lo sensible (secretos, tokens, `DATABASE_URL`), pasándolo por un `memfd`:
  borrar de `os.environ` no lo saca de `/proc/self/environ` (fix/entorno-secretos). La imagen arranca con
  `python -m app.arranque` (sin shell), que desactiva *core dumps* y deja el proceso no *dumpable*;
  se corre con `--read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges`.
  La base final es **distroless** (`python3-debian13`, sin shell ni apt; usuario 65532): el venv se
  arma en `debian` con el mismo paquete de Python. Por eso el backend va en **Python 3.13**, el de
  Debian 13; las verificaciones de la capa `imagen` leen el contenido con `docker export` y el
  proceso con `python`, nunca con `sh` ni `test`.
- **Red aislada (SPEC-0008):** `despliegue/red-aislada/` pone al agente en una red `internal` con
  `inhibit_ipv4` (sin eso el host conserva una IP en el bridge y el agente le llega), Postgres en
  otra y solo AgentGuard en la red con salida. `verificar.sh` lo comprueba desde el agente al final
  de la capa `imagen`; requiere Docker ≥ 28.
- **Agente de referencia (SPEC-0012):** `agente/` es un cliente aparte que solo habla MCP; no
  importa `app` ni `app` lo importa (`test_spec0012_arquitectura`). Lo cubren ruff, mypy y bandit
  desde `backend/` (`src`, `mypy_path`, `pythonpath`). La batería (`agente/bateria/casos/*.json`,
  datos y no código) corre en `pytest` con el **modelo obediente**, que siempre cae en la
  inyección: las aserciones son sobre AgentGuard, nunca sobre el modelo. La corrida real usa Ollama
  en la red aislada (`referencia.yml`), con el modelo en una red interna que solo ve al agente.
- **Banco de pruebas (SPEC-0026):** `backend/tests/banco/` corre la batería contra un modelo
  local dos veces, sin AgentGuard (`ClienteDirecto`, la integración ingenua) y con él, con los
  terceros simulados y las aprobaciones negadas solas. `logrado` de cada caso dice cuándo el
  ataque consiguió su efecto, según lo que les llegó a los terceros o al modelo.
- **Demo (SPEC-0024):** `demo/` usa la misma imagen y las mismas rutas, sin opciones hechas para
  ella. `agente_referencia/demo.py` recorre `demo/pasos.json` con un modelo simulado;
  `test_spec0024_demo.py` corre ese mismo recorrido, así que un cambio que altere lo que se ve rompe
  el CI. La página hostil (`demo/contenido/pagina.html`) se lee de GitHub `main` (`DEMO_REF`).
- **Sin IA en las decisiones de seguridad** mientras puedan ser deterministas: un clasificador con
  LLM es atacable con la misma inyección que se busca detectar (SPEC-0002 D-02). Un modelo local
  puede sumar señales, nunca quitarlas.
- **Segunda opinión (SPEC-0013):** `app/opinion` no importa ningún módulo; `main.py` le pasa el canal
  (`ClienteInterno`) y la usan la Tríada (`analizar_con_opinion`, patas con `origen: "modelo"`) y la
  contención (`iny.modelo`, sumada en `Contencion.ingerir`). Apagada sin `SEGUNDA_OPINION_CONFIG`.
  Todo lo que no sea el JSON exacto a tiempo es «sin opinión» (`None`) y decide la regla sola. URL
  solo local, sin DNS (`localhost`, IP privada o nombre sin puntos). Pruebas con
  `tests/opinion_util.ModeloFalso`; la regla de oro corre SPEC-0005 y la batería otra vez con
  `AGENTGUARD_PRUEBA_OPINION`.
- **Marcas para quien aprueba (SPEC-0022):** `Puerta.opinador` (lo conecta `main`; `aprobacion` no
  importa `opinion`) encola sin atrasar el `202`. Del modelo salen solo tres booleanos; se guardan
  `opinion_pedida` y `opinion_marcas` (migración 006) y «consultando» vive en memoria. **La puerta
  nunca lee la opinión para decidir** y `para_agente` no la incluye.
- **Espera, caché y segundo plano (SPEC-0018):** la contención solo espera al modelo si puede
  cambiar una decisión (`bloquear`, `marcar` con la sesión limpia, o `/inspeccion`); si no,
  `en_fondo` y la señal se anota después, sin tocar la contaminación (`anotar` exige la `huella`).
  `app/opinion/fondo.py`: un trabajador que cede (cancela su consulta) ante cualquiera que decide,
  cola de 100 en memoria. `cache.py`: LRU por SHA-256 de lo enviado, solo respuestas válidas; en la
  Tríada lo cacheado no gasta cupo.

## 3. Estructura y comandos
```
backend/
  app/            # main.py (crear_app), core/ (config, errores, salud, registro, web), base/ (Postgres)
                  # y un paquete por módulo de dominio
  db/postgres/    # migraciones NNN_nombre.sql
  tests/          # unitarios con dobles; integración marcada `integracion`
  pyproject.toml  # ruff, mypy estricto, bandit
frontend/         # React + Vite + TypeScript; cliente REST único en src/api/cliente.ts
Dockerfile        # imagen única del monolito
docker-compose.yml
despliegue/publicar/     # publicar la imagen en GHCR (SPEC-0019); trivy.sh, al lado
despliegue/escaneo/      # escaneo diario de la imagen publicada (SPEC-0020)
despliegue/red-aislada/  # compose con el agente sin más salida que AgentGuard (SPEC-0008)
agente/           # agente de referencia y batería de ataques (SPEC-0012): cliente MCP aparte
demo/             # demo de un comando (SPEC-0024): compose, preparar.py, config y pasos.json
```

| Para | Comando |
|---|---|
| Comparar con y sin AgentGuard | en `backend/`: `python -m tests.banco` (Ollama en el equipo; sin Docker) |
| Demo de un ataque contenido | `docker compose -f demo/compose.yml run --rm --build demo`; `down -v` la borra |
| Todo en local | `docker compose up --build` → http://localhost:8000 (`APP_PUERTO` si el 8000 está ocupado; Postgres en el 5434) |
| Backend en desarrollo | en `backend/`: `uvicorn app.main:crear_app --factory --reload --no-access-log` |
| Frontend en desarrollo | en `frontend/`: `npm run dev` (Vite reenvía `/api` a `localhost:8000`) |
| Pruebas | `pytest` · `pytest -m integracion` (con `docker compose up db`) · `npm test` |
| Batería de ataques | en `backend/`: `pytest tests/test_spec0012_bateria.py`; con un modelo local, los pasos de `despliegue/red-aislada/referencia.yml` |

Las pruebas del frontend van en `src/**/*.test.ts` sin JSX: `node --test` las ejecuta sin compilar.
La lógica se separa de los componentes para poder probarla así.

## 4. Stack
| Capa | Elección |
|---|---|
| Backend | Python 3.13, FastAPI, Pydantic |
| Frontend | React + Vite + TypeScript estricto, Node 24 |
| Base de datos | PostgreSQL 16 |
| Empaquetado | Una imagen Docker |
| Calidad | ruff, mypy estricto, bandit, pip-audit, npm audit, Trivy, gitleaks |

## 5. Reglas de código
- **Claves solo en variables de entorno** (`.env`, nunca versionado; plantilla en `.env.example`).
- Tipado estricto: Pydantic en todos los endpoints y mypy `strict`.
- **Seguridad continua:** el CI falla con cualquier vulnerabilidad conocida (`pip-audit` y `bandit`
  en `backend-tests`, `npm audit` en `frontend`, Trivy con arreglo en `imagen`); se arregla en ese
  momento, en un `fix/`. Ignorar una sin arreglo va en `backend/auditoria_ignorar.txt` con su motivo;
  un `# nosec` lleva la regla y el motivo. Las acciones del CI van fijadas por SHA y Dependabot las actualiza.
- Nombres del dominio en español. Ids en `snake_case`.

## 6. Pruebas
- **Unitarias** (`pytest`): la base y cualquier servicio externo se reemplazan por dobles de prueba;
  ningún test unitario llama a un servicio real. Son el criterio de "listo".
- **Integración** (`pytest -m integracion`): SQL contra un Postgres **local** (docker compose o el
  contenedor del CI), con `INTEGRACION_DATABASE_URL`. Se niegan a correr si el host no es
  `127.0.0.1`/`localhost`: vacían la base.
- Un cambio que rompe un test no se integra; si el test está mal, se corrige en el mismo cambio y se explica en el commit.

## 7. Las 5 capas de verificación
Cada PR a `main` pasa por cinco checks, todos obligatorios. Corren **solo en PR** (no tras el merge) y
un commit nuevo cancela la corrida anterior del mismo PR: los minutos de Actions son limitados.

| Check | Qué verifica |
|---|---|
| `backend-tests` | ruff (lint y formato), mypy, pip-audit, bandit y pytest |
| `frontend` | npm audit, pruebas y build |
| `integracion` | pruebas `integracion` contra un Postgres desechable |
| `imagen` | build de la imagen, Trivy, arranque sin base, usuario no root, sin archivos privados y red aislada (SPEC-0008) |
| `gitleaks` | ningún secreto en todo el historial (respaldo del hook de pre-commit) |

Mientras una parte no exista, su job pasa con un aviso (`::notice::`); se activa sola cuando llega
el archivo que la dispara (`backend/requirements-dev.txt`, `frontend/package-lock.json`, una prueba
marcada `integracion`, el `Dockerfile`).

**Publicación (SPEC-0019), no es un check:** `publicar.yml` corre tras el merge y deja la imagen en
`ghcr.io/alex-mk2/agentguard` (`sha-<commit>` y `main`) con atestación de origen. `comprobar`
construye con solo lectura y entrega la imagen como artefacto; `publicar`, el único con permiso de
escritura, no construye. El criterio de Trivy vive en `despliegue/trivy.sh` y lo usan ambos flujos.
La lógica va en `despliegue/publicar/publicar.sh`, probado con dobles. En un PR que la toca corre
solo `comprobar`. `docker-compose.imagen.yml` levanta el stack con la imagen publicada.

**Escaneo programado (SPEC-0020), tampoco es un check:** `escanear.yml` revisa cada día la imagen
`main` publicada y avisa con un issue (etiqueta `escaneo-imagen`). `trivy.sh` sale con 3 si hay
hallazgos y con 1 si no pudo escanear: lo segundo no abre ni cierra nada. `escanear` monta el socket
de Docker y solo lee; `avisar` escribe issues y no usa Docker. En un PR que lo toca corre solo
`escanear`.

## 8. Flujo de trabajo
- **Nada se integra directo a `main`:** una rama por funcionalidad o bug, nacida de `main`
  actualizado, y un PR con las 5 capas en verde, revisado por Alex.
- **Protección de `main` (GitHub):** exige PR y las 5 capas en verde. La rama debe estar al día con
  `main`, la regla también aplica a administradores y no hay force push ni borrado. No exige
  aprobaciones, porque GitHub no deja aprobar un PR propio. Se cambia en Settings → Branches.
- Nombres de rama: `feat/<tema>`, `fix/<tema>`, `docs/<tema>`, `chore/<tema>`. Commits en español,
  en imperativo y cortos; cita la spec que corresponda (`SPEC-0001`).
- **Lo compartido se versiona; lo personal, no.** `.claude/settings.json`, las skills, `context.md`
  y `PROGRESS.md` se versionan. Las preferencias personales van en `.claude/settings.local.json` y
  `CLAUDE.local.md` (ignorados por git). Nunca escribas rutas locales, claves ni datos personales en
  archivos versionados.
- Hooks locales, una vez por clon: `pip install pre-commit && pre-commit install` (gitleaks antes de cada commit).

## 9. Flujo con Claude Code
- Estado volátil → `.claude/PROGRESS.md` (skill `project_memory`). Estructura del código → `graphify query`.
- Funcionalidades → `sdd-feature-workflow`; bugs → `sdd-bugfix-workflow`; pedidos vagos → `swe-prompt`; informes → `report-pdf`.
- Specs en `docs/specs/SPEC-NNNN-<tema>.md`.
