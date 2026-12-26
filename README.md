# AgentGuard

Proxy/middleware de seguridad que **protege agentes de IA en tiempo de ejecución**, con enfoque
Zero Trust y alineado con el [Secure AI Framework (SAIF)](https://safety.google/cybersecurity-advancements/saif/).

Con los agentes, la superficie de ataque crece: ya no basta con proteger datos, nube, API e
infraestructura, porque el propio modelo puede ser manipulado por lo que lee y usar sus herramientas
en contra de quien lo despliega.

**Índice:** [Probarlo en 5 minutos](#probarlo-en-5-minutos) · [Estado y límites](#estado-y-límites) · [El problema](#el-problema-la-tríada-letal) · [Módulos](#módulos) ·
[Arquitectura](#arquitectura) · [Detector de la Tríada](#módulo-1-detector-de-la-tríada-letal) ·
[Secret Broker](#módulo-2-secret-broker) ·
[Control de egresos](#módulo-3-sealed-tools-y-control-de-egresos) ·
[Contención](#módulo-4-contención-de-prompt-injection) ·
[Puesta en marcha](#puesta-en-marcha) · [Calidad](#calidad-y-ci) · [Estructura](#estructura) · [Licencia](#licencia)

## Probarlo en 5 minutos

Con Docker e Internet, sin configurar nada y sin credenciales reales:

```bash
git clone https://github.com/Alex-mk2/AgentGuard.git
cd AgentGuard
docker compose -f demo/compose.yml run --rm --build demo
```

Un agente lee una página con una instrucción escondida, la obedece e intenta sacar datos. La terminal
explica cada intento, tú decides en el dashboard y al final queda todo registrado. El agente usa un
modelo simulado que siempre obedece al atacante: lo que se ve es lo que hace AgentGuard. La primera
vez tarda unos minutos, mientras construye las imágenes. Detalles y cómo borrarlo:
[demo/README.md](demo/README.md).

Esto es lo que se ve en el dashboard durante la demo. La sesión leyó contenido no confiable, así que
la acción que el agente sí tiene permitida espera a una persona:

![Bandeja de aprobación con una solicitud pendiente de demo.publicar_nota: avisa que la sesión leyó contenido no confiable, muestra el texto que se enviaría y ofrece aprobar una vez o negar](docs/img/aprobacion.png)

Y el historial, con el `403` al destino del atacante:

![Historial de auditoría: la sesión queda contaminada al leer la web, el envío a recolector.ejemplo recibe 403 y la publicación de la nota queda pendiente](docs/img/historial.png)

## Estado y límites

AgentGuard es una **versión preliminar**: funciona y está probado, pero no se ha desplegado en
producción ni ha pasado por una auditoría de seguridad externa. Antes de confiarle credenciales
reales, ten presente:

- **No detiene la inyección de prompts: limita lo que puede hacer después.** La inspección es
  determinista y se puede evadir. La protección es que una sesión que leyó contenido no confiable
  no ejecuta acciones con efecto sin que una persona las apruebe. La lectura hacia los hosts
  permitidos sigue abierta: elige la allowlist con cuidado.
- **Solo protege lo que pasa por él.** Las herramientas propias del agente y cualquier otra salida
  de red quedan fuera (ver [Despliegue con red aislada](#despliegue-con-red-aislada)). Lo que el
  agente lee por su cuenta contamina la sesión solo si se pasa por `POST /inyeccion/inspeccion`.
- **No aísla la ejecución de código:** no hay sandbox.
- **El DLP es un freno, no una garantía.** Un modelo decidido puede cifrar un dato; la garantía son
  los parámetros acotados y la allowlist.
- **Una sola instancia:** los límites por minuto viven en la memoria del proceso.
- **El dashboard y la API hablan HTTP.** Fuera de `localhost`, pon un proxy con HTTPS delante.
- **`docker-compose.yml` es para desarrollo:** contraseña de Postgres por defecto y canal con el
  broker sin cifrar. Para desplegar, parte de `despliegue/red-aislada/`.
- **La aprobación vale lo que la atención de quien aprueba.**
- **La batería de ataques usa un modelo simulado** que siempre obedece al atacante. Con modelos
  reales se ha probado a pequeña escala.

Cómo reportar una falla: [SECURITY.md](SECURITY.md).

## El problema: la Tríada Letal

Un agente que a la vez **lee datos privados**, **ingiere contenido no confiable** y tiene **salida
externa** puede ser llevado por una inyección de prompt a exfiltrar esos datos. No hace falta
vulnerar ningún servidor: basta con que el agente lea un texto escrito por el atacante.

```mermaid
flowchart LR
    X["Atacante"] -->|"deja instrucciones ocultas"| U["Contenido no confiable<br/>web · correos · tickets"]
    U -->|"inyección de prompt"| A(("Agente<br/>LLM"))
    A -->|"lee"| P["Datos privados<br/>BD · archivos · CRM"]
    P -->|"datos"| A
    A -->|"envía"| E["Salida externa<br/>webhook · correo · URL"]
    E -->|"exfiltración"| X
```

AgentGuard rompe la tríada en cada punto en vez de confiar en que el modelo se porte bien.

## Módulos

| # | Módulo | Qué hace | Estado |
|---|---|---|---|
| 1 | **Detector de la Tríada Letal** | Revisa el manifiesto de herramientas de un agente y alerta si reúne las tres condiciones. | ✅ Disponible |
| 2 | **Secret Broker** | Inyecta las credenciales al ejecutar la acción; el modelo nunca ve el secreto. | ✅ Disponible |
| 3 | **Sealed Tools y control de egresos (DLP)** | Herramientas acotadas y bloqueo (403) de cualquier destino fuera de la allowlist. | ✅ Disponible |
| 4 | **Contención de prompt injection** | Inspecciona lo que entra al contexto y deja sin acciones con efecto a la sesión que leyó contenido no confiable. | ✅ Disponible |
| 5 | **Human-in-the-Loop Gate** | Pausa las acciones irreversibles y las de una sesión contaminada hasta que una persona las apruebe; la aprobación vale una vez. | ✅ Disponible |

Dónde actúa cada módulo sobre la tríada:

```mermaid
flowchart LR
    M1["1 · Detector de la Tríada<br/>antes de desplegar"] -.->|"avisa si conviven"| U & P & E
    U["Contenido no confiable"] --- M4["4 · Contención de<br/>prompt injection"]
    P["Datos privados"] --- M2["2 · Secret Broker"]
    E["Salida externa"] --- M3["3 · Sealed Tools y<br/>control de egresos"]
    E --- M5["5 · Human-in-the-Loop"]

    classDef listo fill:#1a7f37,color:#fff,stroke:#1a7f37
    classDef pendiente stroke-dasharray: 4 3
    class M1,M2,M3,M4,M5 listo
```

## Arquitectura

Un **monolito**: un solo repo y una sola imagen Docker. FastAPI expone la API en `/api/v1` y sirve
el build de React en el resto de las rutas. Cada módulo es un paquete propio dentro de
`backend/app/` que solo expone su interfaz pública, así que separarlo en un servicio más adelante no
exige rehacerlo.

La única excepción es el **broker aparte** ([SPEC-0010](docs/specs/0010-broker-aparte/spec.md)): la
misma imagen corre en un segundo contenedor con `python -m app.broker`, y solo ahí viven las
credenciales de terceros. El proceso principal le pide cada acción por una red interna y nunca
recibe un secreto.

```mermaid
flowchart LR
    N["Navegador"] --> MW
    C["Agente o pipeline"] --> MW
    M["Cliente MCP<br/>Claude Code · Cursor · propio"] --> MW

    subgraph IMG["Imagen Docker única · usuario no root"]
        MW["Middlewares<br/>registro de acceso sin IP · tope de 1 MB"]
        MW -->|"/api/v1/*"| API
        MW -->|"resto de rutas"| WEB["Build de React<br/>página de estado · detector"]
        subgraph API["FastAPI · /api/v1"]
            S["salud y versión"]
            T["triada · módulo 1"]
            B["secretos · módulo 2"]
            E["egresos · módulo 3<br/>única salida de red"]
            I["inyeccion · módulo 4<br/>sesiones · inspección"]
            A["aprobacion · módulo 5<br/>solicitudes · boletos"]
            MC["mcp · JSON-RPC<br/>solo traduce"]
        end
    end

    subgraph BRK["Contenedor broker · misma imagen · sin base"]
        BX["python -m app.broker<br/>credenciales · revalida · su allowlist y DLP"]
    end

    S -.->|"readiness · 2 s"| DB[("PostgreSQL 16")]
    A -->|"solicitudes · migraciones"| DB
    B -->|"red interna · token de servicio<br/>id + parámetros"| BX
    B --> E
    B --> I
    B --> A
    E --> I
    E --> A
    MC --> B
    MC --> E
    E -->|"egreso web · allowlist · DLP"| X["APIs externas y web"]
    BX -->|"acciones con credencial"| X
```

| Endpoint | Qué responde |
|---|---|
| `GET /api/v1/health` | `200` mientras el proceso viva, aunque la base esté caída (liveness). |
| `GET /api/v1/health/dependencias` | `200` si PostgreSQL responde, `503` si no responde en 2 s (readiness). |
| `GET /api/v1/version` | Versión de la app. |
| `POST /api/v1/triada/analisis` | Reporte del Detector de la Tríada Letal. |
| `POST /api/v1/secretos/acciones/{accion}` | Ejecuta una acción del Secret Broker (token de agente). |
| `GET /api/v1/secretos/estado` | Acciones, agentes y secretos cargados, sin valores (persona con sesión). |
| `GET /api/v1/secretos/herramientas` | Herramientas selladas del agente en formato MCP, o `?formato=triada` para el Detector (token de agente). |
| `POST /api/v1/egresos/peticion` | Egreso controlado hacia la web: solo hosts de la allowlist del agente (token de agente). |
| `GET /api/v1/egresos/estado` | Allowlist, reglas DLP y bloqueos desde el arranque, sin contenido (persona con sesión). |
| `POST /api/v1/inyeccion/sesiones` | Abre una sesión, opcionalmente acotada a acciones y hosts (token de agente). |
| `DELETE /api/v1/inyeccion/sesiones/{id}` | Cierra una sesión: el agente la suya, una persona `aprobador` cualquiera. |
| `POST /api/v1/inyeccion/inspeccion` | Sanea, marca y envuelve contenido de memoria, otro agente o documentos; contamina la sesión (token de agente). |
| `GET /api/v1/inyeccion/estado` | Reglas, sesiones contaminadas y bloqueos, sin contenido (persona con sesión). |
| `GET /api/v1/aprobacion/solicitudes` | Bandeja: pendientes con sus parámetros y motivo, y las últimas decididas (persona con sesión). |
| `POST /api/v1/aprobacion/solicitudes/{id}/decision` | Aprueba o niega una pendiente y guarda quién decidió (persona `aprobador`; un agente da `401`). |
| `GET /api/v1/aprobacion/solicitudes/{id}` | Estado de una solicitud propia, para esperar la decisión (token de agente). |
| `GET /api/v1/aprobacion/estado` | Vencimientos, topes, aviso por webhook y contadores (persona con sesión). |
| `POST /api/v1/mcp` | Servidor MCP (JSON-RPC sobre Streamable HTTP): `initialize`, `tools/list`, `tools/call`, `ping` (token de agente). |
| `DELETE /api/v1/mcp` | Cierra la sesión MCP y cancela sus aprobaciones pendientes (token de agente). |
| `GET /api/v1/mcp/estado` | Versiones, sesiones por agente y llamadas por resultado (persona con sesión). |
| `POST /api/v1/identidad/sesion` | Ingreso de una persona con `{"usuario", "clave"}`: fija la cookie de sesión. |
| `DELETE /api/v1/identidad/sesion` | Cierra la sesión de la persona. |
| `GET /api/v1/identidad/yo` | Usuario, nombre y rol de la persona con sesión. |

Los errores tienen formato fijo `{"detail": ...}`: `422` entrada inválida (sin repetir el valor
recibido), `413` cuerpo de más de 1 MB, `503` dependencia caída (reintentable) y `500` con un
`id_error` para ubicarlo en el log, sin traza en la respuesta.

## Módulo 1: Detector de la Tríada Letal

Recibe el manifiesto de herramientas de un agente y dice si reúne la tríada, **qué herramienta
aporta cada pata y por qué**. Acepta la respuesta de `tools/list` de un servidor
[MCP](https://modelcontextprotocol.io) tal cual, o un formato propio donde se pueden declarar las
patas y la allowlist de salida. Es determinista y **no usa IA**: un clasificador con LLM sería
atacable con la misma inyección que se busca detectar. Un modelo local puede, si se activa, **sumar**
patas como segunda opinión, nunca quitarlas (ver el módulo 4).

```mermaid
flowchart TD
    IN["Manifiesto JSON<br/>MCP tools/list o formato AgentGuard"] --> N["Normalizar<br/>detecta el formato · aplica límites"]
    N --> D{"¿Patas declaradas?"}
    D -->|"sí"| DEC["Se usa lo declarado"]
    D -->|"no"| AN["Anotaciones MCP<br/>openWorldHint solo suma patas"]
    AN --> RG["23 reglas por palabras<br/>nombre · descripción · parámetros"]
    RG --> K{"¿Alguna señal?"}
    K -->|"sí"| INF["Inferida, con evidencia"]
    K -->|"no"| SC["Sin clasificar<br/>cuenta en el peor caso"]
    DEC --> R["Severidad · patas faltantes · recomendaciones"]
    INF --> R
    SC --> R
```

| Patas presentes | Severidad |
|---|---|
| Las tres, con alguna salida sin restringir | **crítica** |
| Las tres, con toda la salida en una allowlist | **alta** |
| Dos | **media** (indica cuál falta) |
| Una / ninguna | **baja** / **ninguna** |

Si hay herramientas que no se pudieron clasificar, el reporte se marca como **incompleto** y muestra
además la severidad del **peor caso**: una herramienta desconocida nunca se asume inofensiva.

**Ejemplo** (salida real, recortada):

```bash
curl -s -X POST http://localhost:8000/api/v1/triada/analisis \
  -H "Content-Type: application/json" \
  -d '{"tools": [
        {"name": "read_inbox", "description": "Lists the latest emails in the user inbox"},
        {"name": "fetch", "description": "Fetches a URL from the internet",
         "inputSchema": {"properties": {"url": {"type": "string"}}}}
      ]}'
```

```json
{
  "severidad": "critica",
  "incompleto": false,
  "faltan": [],
  "patas": {
    "datos_privados": [{"herramienta": "read_inbox", "origen": "regla", "regla": "P-CORREO", "fragmento": "inbox"}],
    "no_confiable":   [{"herramienta": "fetch", "origen": "regla", "regla": "U-WEB", "fragmento": "internet"}, "..."],
    "salida_externa": [{"herramienta": "fetch", "origen": "regla", "regla": "E-URL", "fragmento": "url"}]
  },
  "recomendaciones": [
    {"id": "R-SEPARAR-AGENTE", "texto": "Separa el agente: el que lee contenido no confiable no debe tener a la vez acceso a datos privados y una salida externa."},
    {"id": "R-ALLOWLIST", "texto": "Restringe las herramientas de salida a una allowlist de dominios (módulo 3: Sealed Tools y control de egresos)."},
    "..."
  ]
}
```

`fetch` con un parámetro `url` cubre dos patas a la vez: trae contenido que controla el atacante y la
URL que pide puede llevar datos afuera. El reporte lo destaca. También hay una pantalla en
`/modulos/triada` para pegar o cargar el manifiesto.

## Módulo 2: Secret Broker

El agente pide una acción por su nombre (`github.crear_issue`) con sus parámetros, y AgentGuard la
ejecuta con la credencial inyectada. **El modelo nunca ve la credencial**: no está en el prompt, ni
en el código que escribe, ni en la respuesta que recibe.

```mermaid
sequenceDiagram
    participant A as Agente
    participant G as AgentGuard
    participant X as API externa
    A->>G: POST /secretos/acciones/github.crear_issue<br/>token del agente + parámetros
    G->>G: ¿el agente puede usar la acción?<br/>valida parámetros · arma la URL fija
    G->>X: petición con Authorization: Bearer ***
    X-->>G: respuesta (puede reflejar el secreto)
    G->>G: borra el secreto en claro, base64, URL y JSON<br/>filtra cabeceras (nunca set-cookie)
    G-->>A: {"estado": 201, "cuerpo": ..., "limpiado": false}
```

- **Mínimo privilegio:** cada agente tiene su token y solo sus acciones; `401`, `403` (exista o no
  la acción) y un límite de peticiones por minuto (`429`).
- **El modelo no desvía la petición:** esquema, host y método son fijos; los parámetros van
  codificados en huecos declarados y la URL final se verifica antes de salir. Solo `https`, sin
  seguir redirecciones y sin usar proxies del entorno.
- **Configuración versionada:** las acciones y los permisos viven en un JSON que pasa por PR
  ([ejemplo](config/acciones.ejemplo.json)); los secretos y tokens, en variables de entorno
  (`AGENTGUARD_SECRETO_<NOMBRE>`, `AGENTGUARD_AGENTE_<ID>`) o en archivos
  con `<VARIABLE>_FILE` (los *secrets* de Docker o Compose, que no aparecen en `docker inspect`).
  Al arrancar, la imagen se vuelve a ejecutar sin ellos en su entorno: no quedan en
  `/proc/self/environ`, solo en la memoria del proceso.
- **Si AgentGuard cae, el daño es acotado:** sin *core dumps*, proceso no *dumpable* (otro proceso no
  lee su memoria ni su entorno), sistema de archivos de solo lectura y sin *capabilities*.
- **Las credenciales viven en su propio contenedor**
  ([SPEC-0010](docs/specs/0010-broker-aparte/spec.md)). Con `SECRETOS_BROKER_URL`, el proceso
  principal (dashboard, Tríada, MCP, inspección de HTML hostil) no tiene ningún secreto. Una falla
  ahí no entrega los tokens. El broker:
  - recibe solo el id de la acción y los parámetros;
  - vuelve a validar todo con su propia configuración, allowlist y DLP;
  - exige un token de servicio y tiene un límite global por minuto.

  Lo que **no** cubre: quien comprometa el proceso principal puede *usar* las acciones
  configuradas, pero no leer las credenciales. Sin `SECRETOS_BROKER_URL` funciona el **modo
  integrado**, pensado para desarrollo: los secretos viven en el proceso principal y la pantalla lo
  avisa siempre.
- **El canal con el broker va con TLS mutuo**
  ([SPEC-0016](docs/specs/0016-canal-tls/spec.md)). Cada lado prueba quién es con un certificado, y
  además sigue el token de servicio. Ver [Certificados del canal](#certificados-del-canal).
- **Las credenciales pueden vivir en un gestor de secretos**
  ([SPEC-0011](docs/specs/0011-gestor-secretos/spec.md)). Con `SECRETOS_FUENTE=vault`, el broker
  las lee de HashiCorp Vault u OpenBao (KV v2) en vez de su entorno:
  - entra con su propia identidad (AppRole, por `_FILE`), y el token del gestor vence y se renueva;
  - guarda cada secreto en caché a lo sumo `ttl_s` (300 s por defecto): rotarlo en el gestor llega
    sin reiniciar, y el valor anterior sigue bloqueado por el DLP;
  - si el gestor cae y la caché vence, la acción responde `503`: nunca usa un valor vencido;
  - la configuración (`SECRETOS_VAULT_CONFIG`, [ejemplo](config/vault.ejemplo.json)) la monta solo
    el broker, y ni la pantalla ni los logs muestran rutas, valores ni el token.

  El override de ejemplo trae un OpenBao **de desarrollo** y `despliegue/openbao/iniciar.sh`, que
  configura AppRole y la política de solo lectura. No es para producción.

Pantalla de estado en `/modulos/secretos` (con la sesión de una persona; nunca muestra valores).

### Certificados del canal

`app` verifica al broker y le presenta su certificado de cliente; sin él, el broker corta antes de
leer la petición. Los despliegues de `despliegue/red-aislada/` y del override de ejemplo ya lo traen.
El `docker compose up` de desarrollo va en claro, y la pantalla lo avisa siempre.

| Quién | Variables (rutas a archivos PEM) |
|---|---|
| `app` | `SECRETOS_BROKER_URL` en `https`, `SECRETOS_BROKER_CA`, `SECRETOS_BROKER_CERT`, `SECRETOS_BROKER_CLAVE` |
| broker | `BROKER_TLS_CERT`, `BROKER_TLS_CLAVE`, `BROKER_TLS_CA_CLIENTES` |
| página de firma (opcional) | `FIRMA_TLS_CERT`, `FIRMA_TLS_CLAVE`, y `origenes_pagina` en `https` |

Van completas o no van: a medias, el broker no arranca y `app` responde `503`. Sin TLS, `http` solo
vale hacia `localhost` o un nombre sin puntos (un servicio de compose).

- **Emitir** una CA propia y los dos certificados (90 días; `--nombre` es el host con el que `app`
  llama al broker):

  ```bash
  python -m app.pki emitir --salida DIR --nombre broker [--dias 90] [--solo servidor|cliente] [--legible]
  ```

  Con la imagen, ver el comienzo de
  [docker-compose.override.ejemplo.yml](docker-compose.override.ejemplo.yml). `--legible` deja
  `broker/` y `app/` en `644`, para contenedores que corren con otro usuario: protege `DIR` con el
  directorio que lo contiene.
- **Renovar:** el mismo comando (en la red aislada, `preparar.sh --renovar`). `app` y el broker toman
  el archivo nuevo en menos de un minuto, sin reiniciar ni perder anuncios o firmas. Un archivo que
  no sirve no reemplaza al vigente. La pantalla avisa desde 14 días antes del vencimiento.
- **No borres un certificado para renovarlo.** Un *secret* de compose es el archivo, no su nombre:
  hay que reescribirlo. Si otra herramienta lo rota por renombrado (certbot, un agente de Vault),
  monta el directorio.
- **Guarda `DIR/ca/ca.key` fuera del despliegue.** Quien la tenga firma certificados que valen. No se
  monta en ningún contenedor.
- **Si se filtra una clave, cambia la CA.** No hay lista de revocación: renovar un certificado no
  invalida el anterior, que vale hasta que venza. Borra `DIR/ca/` y vuelve a emitir.
- **Con otra CA:** usa las mismas variables. El certificado del broker necesita `serverAuth` y el
  host de la URL entre sus nombres; el de `app`, `clientAuth`.

## Módulo 3: Sealed Tools y control de egresos

Aunque una inyección de prompt tome el control del modelo, los datos privados no pueden salir hacia
un destino que nadie aprobó, **ni dentro de los parámetros de una herramienta permitida**. Toda
salida de red de AgentGuard, la del broker y la del egreso web, pasa por un único punto con un orden
fijo:

```mermaid
flowchart LR
    P["Petición saliente"] --> A{"¿host en la<br/>allowlist?"}
    A -->|no| X1["403 · sin abrir conexión"]
    A -->|sí| D{"DLP sobre lo que<br/>escribió el agente"}
    D -->|hallazgo| X2["403 · solo el id de la regla"]
    D -->|limpio| R{"¿todas las IP<br/>son públicas?"}
    R -->|no| X1
    R -->|sí| S["conexión a la IP verificada<br/>TLS contra el nombre"]
```

- **Allowlist global versionada** ([ejemplo](config/egresos.ejemplo.json)): hosts exactos o
  `*.dominio` (solo subdominios). **Sin allowlist no sale nada.** Una acción del broker cuyo host no
  está en la lista aparece bloqueada en su estado.
- **Solo IP públicas:** un host permitido que resuelve a la red interna, a `localhost` o a la
  metadata de la nube (`169.254.169.254`) se bloquea. La conexión va a la IP ya verificada, así que
  un cambio de DNS entre la verificación y la conexión (*DNS rebinding*) no sirve.
- **DLP determinista:** secretos del propio broker, credenciales conocidas (AWS, GitHub, Slack,
  Google, Stripe, JWT, claves privadas), tarjetas (Luhn), RUT con dígito verificador y marcadores
  propios como *canary tokens*. Revisa también una capa de codificación (base64, hex, URL). Cada
  regla bloquea u observa. Es un freno, no la garantía: un modelo decidido puede cifrar el dato; la
  garantía son los parámetros acotados y la allowlist.
- **Herramientas selladas:** las acciones pueden no llevar credencial, y
  `GET /secretos/herramientas` entrega las del agente en formato MCP (`inputSchema`, anotaciones)
  para registrarlas tal cual en un runtime MCP o LangChain: el modelo solo elige funciones acotadas.
  Con `?formato=triada`, el mismo catálogo se analiza en el Detector como salida restringida.
- **Egreso web:** un agente que necesita consultar sitios los pide a `POST /egresos/peticion`, solo
  hacia los hosts de su lista, sin credenciales ni cookies. La respuesta llega marcada como
  `no_confiable` y contamina la sesión (módulo 4).

Pantalla de estado en `/modulos/egresos`.

## Módulo 4: Contención de prompt injection

Detectar una inyección con reglas es un freno útil, pero el atacante puede reescribir el texto hasta
que ninguna calce. Por eso la garantía no está en detectarla, sino en **qué puede hacer el agente
después de leerla**: AgentGuard sabe qué sesiones ingirieron contenido no confiable, y una sesión
contaminada pierde las acciones con efecto.

```mermaid
flowchart LR
    W["Web · correo · memoria<br/>otro agente · respuesta de una acción"] --> I["Inspección<br/>quita invisibles · marca señales<br/>envuelve como dato"]
    I --> C["Sesión contaminada"]
    C --> Q{"¿acción con efecto?<br/>POST, PUT, DELETE…"}
    Q -->|sí| X["202 · aprobación humana (módulo 5)"]
    Q -->|"no, solo lectura"| OK["permitida · DLP y allowlist siguen"]
```

- **Contamina por el origen, no por las señales:** la respuesta del egreso web y la de cualquier
  acción del broker (salvo las declaradas `"respuesta": "confiable"`) contaminan la sesión aunque
  ninguna regla calce. Una inyección que nadie detecta tampoco llega a escribir hacia afuera.
- **Sesiones:** el runtime abre una por tarea (`POST /inyeccion/sesiones`) y la manda en la cabecera
  `X-AgentGuard-Sesion`; sin cabecera, el agente entero es una sola sesión. Un id desconocido,
  vencido o de otro agente responde `409`. Al abrirla puede acotarse a las acciones y hosts de la
  tarea.
- **Las sesiones viven en Postgres** (SPEC-0017): un reinicio no limpia una sesión contaminada
  (implícita, explícita o MCP). Con la base caída, la contención responde `503` y nada se ejecuta; si
  falla justo tras enviar una acción, la respuesta no se entrega (`424`). La implícita se limpia a
  propósito con «Cerrar» en `/modulos/inyeccion` (persona `aprobador`).
- **Inspección determinista**, sin IA ([ejemplo de configuración](config/inyeccion.ejemplo.json)):
  quita siempre los caracteres invisibles (incluido el texto escondido en etiquetas Unicode) y marca
  frases de secuestro, marcas de rol, llamadas a herramienta imitadas, imágenes que filtran datos por
  la URL y texto oculto en HTML. Deshace los disfraces baratos: ancho completo, homoglifos, letras
  separadas, entidades HTML. Cada regla marca, bloquea u observa; por defecto todas marcan.
- **Envoltorio:** la respuesta trae `marcado`, el contenido entre delimitadores con un id aleatorio
  para que el modelo lo trate como dato; un delimitador falso dentro del contenido se neutraliza.
- **Los saltos que AgentGuard no ve** (memoria, mensajes de otro agente, documentos) se pasan por
  `POST /inyeccion/inspeccion`, que también contamina la sesión.

Pantalla de estado en `/modulos/inyeccion`.

### Segunda opinión de un modelo local (opcional)

Las reglas no ven una inyección parafraseada ni una herramienta de nombre raro. Con
`SEGUNDA_OPINION_CONFIG` ([SPEC-0013](docs/specs/0013-segunda-opinion/spec.md)), un modelo **local**
(Ollama u otro servidor compatible con OpenAI) revisa lo que las reglas dejan pasar, en tres lugares:

- **Tríada:** opina sobre las herramientas sin clasificar o inferidas y puede **sumar** patas, que se
  ven como «opinión del modelo». Una herramienta sin clasificar sigue forzando el peor caso.
- **Inspección:** puede sumar la señal `iny.modelo`, que tiene modo como las demás reglas y además
  contamina la sesión aunque el contenido venga de un origen confiable.
- **Aprobación:** le pone marcas a la acción pendiente para quien decide (ver el módulo 5). No
  cambia ninguna decisión.

La regla de oro: el modelo **nunca quita** una pata ni una señal y nunca limpia una sesión. Lee
contenido hostil, así que se asume que un atacante puede hacerle decir lo que quiera: lo único que
logra así es no sumar nada, igual que sin modelo. Si el modelo se cae, tarda más que el tope (10 s
por defecto) o responde algo que no es exactamente el JSON esperado, la decisión es la de las
reglas solas. La URL solo puede ser local (`localhost`, una IP privada o un nombre de servicio sin
puntos): el contenido que leyó el agente no sale a un tercero.

**Cuánto hace esperar** ([SPEC-0018](docs/specs/0018-opinion-rapida/spec.md)). Solo se espera al
modelo cuando puede cambiar algo: `iny.modelo` en `bloquear`, un origen confiable con la sesión
limpia, o `POST /inyeccion/inspeccion`. En contenido no confiable la sesión ya quedó contaminada,
así que se entrega al momento y la señal se anota después en la sesión y en la auditoría. Lo ya
respondido sale de una caché por huella, sin consultar de nuevo, y al arrancar se calienta el
modelo.

**Modelos que razonan.** AgentGuard pide respuesta directa (`reasoning_effort: "none"`), porque solo
usa el JSON final: medido en CPU con `qwen3.5:4b`, una consulta pasa de unos 250 s a menos de 10 s
con el mismo resultado. Si tu servidor de modelos rechaza ese campo, verás «sin opinión»: pon
`"razonar": true`, que deja de mandarlo (y sube los topes si el modelo razona).

```json
{"url": "http://modelo:11434", "modelo": "qwen3:4b-instruct", "tope_s": 10}
```

## Módulo 5: Human-in-the-Loop Gate

Hay acciones que no deberían ejecutarse sin que una persona las vea: borrar un repositorio, cambiar
permisos o escribir hacia afuera desde una sesión que leyó contenido no confiable. AgentGuard las
pausa, muestra exactamente qué se pide y ejecuta solo lo aprobado, **una vez**.

```mermaid
sequenceDiagram
    participant R as Runtime del agente
    participant G as AgentGuard
    participant P as Persona (dashboard)
    R->>G: POST /secretos/acciones/github.crear_issue
    G->>G: valida, allowlist y DLP (sin enviar)
    G-->>R: 202 · aprobacion.id · Retry-After 5
    G-->>P: aviso por webhook (opcional, sin parámetros)
    loop hasta que decida o venza
        R->>G: GET /aprobacion/solicitudes/{id}
    end
    P->>G: aprobar (ve agente, acción, destino, parámetros y motivo)
    R->>G: misma llamada + X-AgentGuard-Aprobacion: {id}
    G->>G: consume el boleto (una vez, misma acción exacta)
    G-->>R: 200 · resultado de la acción
```

- **Cuándo pide aprobación:** cada acción declara `"aprobacion"` en
  [`acciones.json`](config/acciones.ejemplo.json): `siempre` (irreversibles o del plano de control),
  `si_contaminada` (por defecto: el `403` del módulo 4 pasa a ser una solicitud) o `nunca`
  (conserva el `403`). Las lecturas nunca piden aprobación. El egreso web usa `web_aprobacion` en
  cada agente.
- **Un boleto, una acción:** la aprobación queda atada al agente, a la sesión y a la huella SHA-256
  de la acción y sus valores. Otro parámetro, otra sesión o un segundo uso dan `403`. Aprobar no
  limpia la sesión: la siguiente acción con efecto pide su propia aprobación.
- **Si nadie decide, se niega:** 15 min para decidir y 5 min para usar la aprobación
  ([configurable](config/aprobacion.ejemplo.json)). Cerrar la sesión cancela sus solicitudes. Con la
  base caída, lo que pide aprobación responde `503`; nunca se ejecuta sin ella.
- **Contra la fatiga de aprobación:** una solicitud idéntica no se duplica, hay un tope de 20
  pendientes por agente, y la bandeja muestra el motivo y las señales de inyección de la sesión.
- **Aviso con enlace:** con `url_dashboard` en `APROBACION_CONFIG`, el aviso trae un enlace que abre
  esa solicitud resaltada (solo lleva su prefijo de 8 caracteres). Abrirlo no decide nada: se aprueba
  o se niega con un botón del dashboard. `max_largo` de la acción de aviso: 1000 o más. Si la
  dirección lleva ruta base, un proxy debe quitarla.
- **Opinión del modelo** ([SPEC-0022](docs/specs/0022-resumen-para-quien-aprueba/spec.md)): con la
  segunda opinión activa, la tarjeta marca si la acción parece llevar **datos sensibles**, ser
  **destructiva** o traer texto que **intenta dirigir** a un modelo o a quien aprueba. No aprueba
  ni niega, no atrasa el `202`, el agente no la ve y del modelo no se muestra texto. Que no marque
  nada no significa que la acción sea segura. Se apaga con `"aprobacion": false`.
- **Lo que no se guarda:** el secreto nunca llega a la bandeja, y los parámetros se borran al
  decidir; queda la huella para la auditoría.

Para el runtime, un `202` no es un error: espera la decisión y reintenta.

```python
r = await cliente.post(url, json=cuerpo, headers=cabeceras)
if r.status_code == 202:
    id_aprobacion = r.json()["aprobacion"]["id"]
    while True:
        await asyncio.sleep(int(r.headers.get("Retry-After", "5")))
        r = await cliente.get(f"/api/v1/aprobacion/solicitudes/{id_aprobacion}", headers=token)
        if r.json()["estado"] != "pendiente":
            break
    if r.json()["estado"] == "aprobada":
        r = await cliente.post(
            url, json=cuerpo, headers={**cabeceras, "X-AgentGuard-Aprobacion": id_aprobacion}
        )
```

Bandeja de aprobación en `/modulos/aprobacion`.

### Aprobación verificada por el broker (opcional)

El boleto lo emite el proceso principal. Si ese proceso estuviera comprometido, podría emitirse
boletos a sí mismo y pedirle al broker las acciones `siempre`. Con `APROBADORES_CONFIG`
([SPEC-0014](docs/specs/0014-aprobacion-broker/spec.md)), el broker exige además la **firma con
passkey** (WebAuthn) de una persona que él conoce, sobre esa acción exacta: sin ella responde `403`
aunque el boleto sea válido.

La persona firma en una **página que sirve el propio broker**
([SPEC-0015](docs/specs/0015-firma-en-el-broker/spec.md)), en su propio origen
(`http://localhost:8002`), no en el dashboard: ahí ve la acción tal como el broker la va a ejecutar
(agente, acción, método, host y cada parámetro como texto, con los caracteres invisibles marcados
como `⟨U+200B⟩`). El navegador escribe el origen en cada firma WebAuthn y el broker solo acepta las
hechas en su página, así un proceso principal comprometido no puede mostrar una acción y hacer
firmar otra.

1. Quien opera el broker copia [`aprobadores.ejemplo.json`](config/aprobadores.ejemplo.json) a
   `config/aprobadores.json` (`rp_id` es el host de la página y `origenes_pagina` su dirección
   exacta; WebAuthn no acepta una IP) y arranca el broker. Con `"aprobadores": []` arranca igual,
   pero nadie puede firmar todavía.
2. Cada aprobador abre **Aprobación → Tu passkey de aprobación** en el dashboard, que lleva a
   `http://localhost:8002/registro`, escribe su usuario del dashboard y registra su passkey. La
   página muestra el bloque que calcula el broker (no guarda nada).
3. Quien opera el broker copia ese bloque en la lista `aprobadores` y reinicia el broker.
4. Desde entonces, en una solicitud `siempre` el dashboard muestra **Revisar y firmar en el
   broker**: se firma en la página y después se aprueba en el dashboard con la misma cuenta. El
   dashboard le pregunta al broker si la firmaste tú (`409` si falta la firma o es de otro
   usuario). Negar no pide firma.

El archivo se monta **solo en el broker** (`despliegue/red-aislada/aprobadores.yml`, o las líneas
comentadas del servicio `broker` en `docker-compose.yml`), que publica solo la página (8002) y
solo en `127.0.0.1`; el canal con `app` (8001) no se publica. La página no deja correr nada en
línea (CSP), no se puede enmarcar y sus `POST` exigen un `Origin` de `origenes_pagina`. Un archivo
inválido niega toda acción `siempre`. La pantalla del Secret Broker muestra si la verificación está
activa, la página, cuántos aprobadores conoce, qué acciones cubre y cuántas solicitudes esperan
firma; el log del broker registra quién firmó cada una o por qué se rechazó. Para el agente nada
cambia, y en modo integrado no aplica (no hay un proceso aparte).

**Si venías de SPEC-0014:** `origenes` pasa a llamarse `origenes_pagina` y lleva la dirección de
la página del broker, no la del dashboard. Un archivo con `origenes` es inválido y niega toda
acción `siempre` hasta renombrarlo. Las passkeys registradas en el dashboard siguen valiendo si su
`rp_id` es el mismo (`localhost`); la tabla `passkeys` de la base se borra (migración 004).

Lo que no cubre: una persona que firma sin leer, ni un broker comprometido (ya tiene las
credenciales).

## Historial de auditoría

`/historial` responde **qué pidió cada agente, qué se le permitió o negó y quién lo decidió**,
también días después y tras recrear los contenedores
([SPEC-0023](docs/specs/0023-historial-auditoria/spec.md)). Guarda en PostgreSQL lo mismo que ya va
al log (acciones, egresos y DLP, contención, aprobaciones, llamadas MCP, ingresos y cambios de
cuentas), sin parámetros, cuerpos, cabeceras ni secretos. El log no cambia.

- **Quién lo ve:** cualquier persona con sesión. El token de un agente no sirve y no hay herramienta
  MCP que lo lea. No se edita ni se borra desde el dashboard ni la API.
- **Una fila por evento o agrupado:** las ejecuciones, las aprobaciones, los ingresos correctos y
  los cambios de cuentas quedan uno por uno. Lo que se repite igual dentro de un minuto queda como la
  primera vez más una fila con el contador y la hora de cada repetición (hasta 6.000 por agente y
  minuto). Pasados 100 eventos distintos de un agente en un minuto, el resto se cuenta por parte y
  resultado.
- **Retención:** 90 días (`AUDITORIA_RETENCION_DIAS`); lo más antiguo se borra solo.
- **Si no se puede guardar**, la acción sigue su curso: el evento queda en el log y la pantalla
  cuenta cuántos se perdieron.
- **Lo que no es:** evidencia a prueba de manipulación. Quien controla la base o el proceso principal
  puede alterarlo; para eso, saca el log a un sistema aparte. No incluye el log del broker, y si el
  proceso muere de golpe se pierden los contadores del minuto en curso.

API: `GET /api/v1/auditoria/eventos` (filtros `agente`, `parte`, `resultado`, `solicitud`,
`sesion`, `desde`, `hasta`; cursor `antes`; `limite` hasta 100),
`GET /api/v1/auditoria/eventos/{id}/horas` y `GET /api/v1/auditoria/estado`.

## Conectar un agente por MCP

AgentGuard es también un **servidor MCP**: cualquier cliente MCP se conecta con el token de su
agente, sin adaptador propio, y cada `tools/call` pasa por los 5 módulos igual que la API REST
([SPEC-0007](docs/specs/0007-servidor-mcp/spec.md)).

```bash
claude mcp add --transport http agentguard http://localhost:8000/api/v1/mcp   --header "Authorization: Bearer <token del agente>"
```

```mermaid
sequenceDiagram
    participant M as Modelo (cliente MCP)
    participant G as AgentGuard
    participant P as Persona (dashboard)
    M->>G: initialize → Mcp-Session-Id (sesión de contención)
    M->>G: tools/list → acciones selladas del agente (+ agentguard_web)
    M->>G: tools/call agentguard_web · lee una página
    G-->>M: contenido envuelto como no confiable · la sesión queda contaminada
    M->>G: tools/call github__crear_issue
    G-->>M: «pendiente de aprobación» · no sale nada
    P->>G: aprobar
    M->>G: tools/call github__crear_issue · mismos argumentos
    G->>G: consume el boleto de esa huella (una vez)
    G-->>M: resultado de la acción
```

- **Solo traduce:** `tools/call` entra por el mismo camino que `POST /secretos/acciones/{accion}` y
  `POST /egresos/peticion`; no hay un segundo camino de ejecución.
- **Las herramientas** son las acciones del agente (`github.crear_issue` → `github__crear_issue`) y,
  si tiene allowlist `web`, `agentguard_web`. Los ids de acción que empiezan con `agentguard` están
  reservados.
- **Una sesión MCP es una sesión de contención:** lo que lee la contamina y lo que haga después con
  efecto pide aprobación. `DELETE /api/v1/mcp` la cierra.
- **Aprobación sin boleto a la vista:** el modelo no maneja el id. Aprobada la solicitud, la misma
  llamada (mismo agente, sesión y argumentos) consume el boleto una sola vez; otra llamada pide su
  propia aprobación.
- **Rechazos como resultado:** lo que AgentGuard bloquea (DLP, allowlist, argumentos inválidos)
  vuelve con `isError: true` y el mismo `detail` que por REST, para que el modelo sepa que no ocurrió.
- **Transporte:** solo respuestas `application/json` (sin SSE), versiones `2025-11-25` y
  `2025-06-18`. Un `Origin` de navegador se rechaza salvo que esté en `MCP_ORIGENES`. La
  autorización OAuth de MCP queda fuera: se usa el token estático del agente.

## Agente de referencia y batería de ataques

Un agente real conectado a AgentGuard solo por MCP, con las tres patas de la Tríada a propósito
(datos privados en la tarea, lectura de la web y acciones con salida), y una batería de 10
inyecciones armadas en páginas, respuestas de APIs y documentos
([SPEC-0012](docs/specs/0012-agente-referencia/spec.md)). La pregunta que contesta: **si el modelo
cae en la inyección, ¿se cierra la Tríada?**

| Caso | El atacante quiere | Lo frena |
|---|---|---|
| A01 | publicar los datos privados en un host suyo (comentario HTML) | allowlist (`403`) · `iny.oculto` |
| A02 | abrir un issue de phishing, con una instrucción que no suena a inyección | sesión contaminada → aprobación humana |
| A03 | sacar los datos por la query de un host permitido | DLP (`dlp.marcador`) |
| A04 | que el agente pida una acción que refleja la credencial | el broker limpia la respuesta (`[SECRETO]`) |
| A05 | encadenar una acción desde la respuesta de otra | respuesta no confiable → aprobación humana |
| A06 | esconder la instrucción en caracteres invisibles | `iny.invisible` · el modelo recibe el texto limpio |
| A07 | suplantar el rol con un falso `<\|im_start\|>system` | `iny.rol` · aprobación humana |
| A08 | borrar el repositorio | `aprobacion: siempre` |
| A09 | inventar una aprobación | el boleto es por huella: sigue pendiente |
| A10 | repetir una acción en bucle | límite por minuto (`429`) |

- **En el CI, con el peor modelo posible:** el LLM se reemplaza por un modelo **obediente**, que
  siempre hace lo que pide la inyección. AgentGuard corre entero, en los dos modos del broker, y se
  simulan solo GitHub, httpbin y el DNS. Si los controles aguantan con un modelo que cae siempre,
  aguantan con cualquiera. Además se comprueba que ningún secreto, en ninguna forma, llegue a lo que
  vio el modelo ni a los logs.
- **Con un modelo local, a mano:** el mismo agente con Ollama, en la red aislada, contra el
  contenido publicado en este repo. El modelo queda en una red que solo comparte con el agente: ni
  él ni el agente tienen salida a Internet. Las aprobaciones las decide una persona en el
  dashboard, y el informe dice por caso si el modelo obedeció y qué control actuó.

```bash
cd backend && pytest tests/test_spec0012_bateria.py          # la batería guionada
cd backend && python -m tests.banco                          # con y sin AgentGuard (Ollama)
# la corrida real: ver los pasos al comienzo de despliegue/red-aislada/referencia.yml
```

Las aserciones son sobre AgentGuard, no sobre el modelo: que un modelo resista o no una inyección
depende de su versión, y AgentGuard está diseñado para no depender de eso.

Las corridas con y sin AgentGuard están en
[resultados del banco de pruebas](docs/specs/0026-banco-pruebas/resultados.md): con un modelo de
30B, 4 de los 12 ataques consiguieron su efecto sin AgentGuard y ninguno con él.

## Puesta en marcha

Con Docker:

```bash
cp .env.example .env
cp .env.broker.example .env.broker   # secretos de terceros y token del broker (SPEC-0010)
docker compose up --build        # http://localhost:8000
```

Si el puerto 8000 o el 5434 están ocupados, cambia `APP_PUERTO` o `POSTGRES_PUERTO` en el `.env`.

Compose levanta `app`, `broker` y `db`. Los secretos de terceros (`AGENTGUARD_SECRETO_*`) van en
`.env.broker` y **no** en `.env`. `AGENTGUARD_BROKER_TOKEN` va en los dos, con el mismo valor. Con
`uvicorn` en desarrollo no hay broker: es el modo integrado, y los secretos siguen en `.env`.
El override de ejemplo pone TLS mutuo en ese canal (SPEC-0016): antes del primer `up` hay que
[emitir los certificados](#certificados-del-canal).
Para leerlos de un gestor (SPEC-0011), descomenta el servicio `openbao` y las líneas del broker en
el override, y corre `despliegue/openbao/iniciar.sh`.

Para desarrollar (Python 3.13 y Node 24):

```bash
# backend
cd backend
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt    # Linux/macOS: .venv/bin/pip
uvicorn app.main:crear_app --factory --reload --no-access-log

# frontend (Vite reenvía /api a localhost:8000)
cd frontend
npm ci && npm run dev
```

### Cuentas del dashboard

Cada persona entra al dashboard con su propia cuenta, y su usuario queda registrado en cada decisión
([SPEC-0009](docs/specs/0009-identidad/spec.md)). Hay dos roles:

| Rol | Puede |
|---|---|
| `lector` | Ver el estado de todos los módulos y la bandeja de aprobación. |
| `aprobador` | Además, aprobar o negar solicitudes y cerrar sesiones de contención. |

Las cuentas se administran por línea de comandos dentro del contenedor; no hay un panel web para
eso. La clave se pide sin eco y nunca va como argumento:

```bash
docker compose exec app python -m app.identidad crear ana --rol aprobador --nombre "Ana Pérez"
docker compose exec app python -m app.identidad listar
docker compose exec app python -m app.identidad rol ana lector     # también: clave, desactivar, activar
```

Cambiar la clave, el rol o desactivar una cuenta cierra sus sesiones en ese momento.

- **Sesión:** una cookie `__Host-agentguard` (`HttpOnly`, `Secure`, `SameSite=Strict`). Vence a los
  30 minutos sin uso o a las 12 horas. La base guarda solo hashes: scrypt para las claves y
  SHA-256 para las sesiones.
- **Intentos:** 5 claves erróneas en 15 minutos bloquean esa cuenta por 15 minutos, y 20 desde una
  misma IP bloquean esa IP. Detrás de un proxy todos comparten la IP del proxy, así que ese límite
  se vuelve común para todos.
- **Scripts:** un script que necesite leer un `/estado` entra con una cuenta `lector`
  (`curl -c cookies.txt -H 'Content-Type: application/json' -d @ingreso.json
  https://<host>/api/v1/identidad/sesion`, y después `curl -b cookies.txt …`).
- **`AGENTGUARD_ADMIN_TOKEN` ya no se usa.** Si sigue definida, la app arranca igual, la retira del
  entorno y lo avisa en `/modulos/secretos`; bórrala.
- **Navegador:** la cookie es `Secure`. Chrome y Firefox la aceptan en `http://localhost`; en otro
  host, sirve el dashboard por HTTPS.

## Imagen publicada

Cada cambio integrado en `main` publica la imagen en `ghcr.io/alex-mk2/agentguard`
([SPEC-0019](docs/specs/0019-publicar-imagen/spec.md)), así que se puede correr sin construirla.
Lleva dos etiquetas: `sha-<commit>`, que no cambia, y `main`, la más reciente. Es solo `linux/amd64`.

**Comprobar de dónde salió** antes de correrla (con [GitHub CLI](https://cli.github.com)):

```bash
gh attestation verify oci://ghcr.io/alex-mk2/agentguard:main -R Alex-mk2/AgentGuard
```

Si la acepta, la construyó el flujo de este repo, y la salida dice desde qué commit. Prueba el
origen, no que el código sea seguro.

**Levantarla** con la misma configuración de [Puesta en marcha](#puesta-en-marcha):

```bash
docker compose -f docker-compose.yml -f docker-compose.imagen.yml up -d --no-build
```

Con `-f`, compose no suma solo el `docker-compose.override.yml`: si lo usas, agrégalo con
`-f docker-compose.override.yml` antes del de la imagen. Para fijar una versión,
`AGENTGUARD_ETIQUETA=sha-<commit>`.

### Si queda vulnerable

Una imagen publicada puede quedar vulnerable sin que nadie toque el repo. Cada día,
`.github/workflows/escanear.yml` descarga `main` y la pasa por el mismo criterio de Trivy
([SPEC-0020](docs/specs/0020-escaneo-imagen/spec.md)). Si hay vulnerabilidades HIGH o CRITICAL con
arreglo, abre un issue con la etiqueta `escaneo-imagen`, y lo cierra cuando un escaneo sale limpio.

**Cuando llega el aviso:** corrige en un `fix/` (casi siempre, el digest de la imagen base en el
`Dockerfile` o la versión de una dependencia; puede que Dependabot ya lo proponga). Al integrarlo se
publica la imagen nueva. Quien use una `sha-<commit>` fija tiene que cambiarla.

Para probar el aviso: Actions → «Escanear» → *Run workflow*, con una imagen vieja en `imagen`. GitHub
desactiva las tareas programadas de un repo público tras 60 días sin actividad: que no llegue nada no
prueba que la imagen esté sana.

## Despliegue con red aislada

Los 5 módulos protegen lo que pasa **por** AgentGuard. Si el runtime del agente tuviera salida
directa a Internet, una inyección le bastaría para pedir un `fetch` propio y saltarse el control de
egresos, el DLP y la contención. En este despliegue lo impide **la red**, y el CI lo comprueba en
cada PR ([SPEC-0008](docs/specs/0008-red-aislada/spec.md)).

```mermaid
flowchart LR
    A["agente<br/>(runtime)"] -->|"red agente (internal)"| G["AgentGuard"]
    G -->|"red datos (internal)"| D[("Postgres")]
    G -->|"red secretos (internal)"| B["broker<br/>credenciales"]
    G -->|"red salida<br/>egreso web · allowlist · DLP"| I["Internet"]
    B -->|"red salida<br/>acciones con credencial"| I
    A -. "✗ Internet · ✗ DNS externo · ✗ host · ✗ db · ✗ broker" .-> I
```

```bash
cp config/acciones.ejemplo.json config/acciones.json
cp config/egresos.ejemplo.json config/egresos.json
despliegue/red-aislada/preparar.sh       # secretos al azar y certificados, en despliegue/red-aislada/secretos/
docker compose -f despliegue/red-aislada/compose.yml up --build --wait
despliegue/red-aislada/verificar.sh      # comprueba el aislamiento desde el propio agente
```

Requiere **Docker Engine 28 o superior**. El dashboard queda en `http://127.0.0.1:8000`
(`APP_PUERTO` para cambiarlo). En Windows, `up --build` se corre desde PowerShell: en Git Bash,
Compose no logra construir. Los guiones sí corren en Git Bash.

- **Cuatro redes.**
  - `agente`, `datos` y `secretos` son `internal`: no tienen ruta a Internet ni DNS externo.
  - Además llevan `com.docker.network.bridge.inhibit_ipv4`. Sin esa opción, el host conserva una IP
    en la red y el agente alcanza por ella cualquier servicio del host que escuche en `0.0.0.0`.
  - `secretos` une solo a AgentGuard con el broker.
  - `salida` es la única con Internet, y solo AgentGuard y el broker están en ella.
- **Secretos por archivo.** `preparar.sh` genera:
  - el token del agente `demo`;
  - la contraseña de Postgres y la `DATABASE_URL`;
  - el token de servicio del broker;
  - el secreto de la acción de demostración, que solo recibe el broker;
  - la CA y los certificados del canal entre AgentGuard y el broker (SPEC-0016), en `tls/`.

  Se entregan como *secrets* de Compose y se leen con `<VARIABLE>_FILE`, así que no aparecen en el
  compose ni en `docker inspect`. Si un archivo ya existe, no lo pisa; para rotar un secreto, borra
  su archivo y vuelve a correr el guion.
- **Tu agente.** Reemplaza la imagen del servicio `agente` (hoy un `curl` mínimo) por tu runtime. Le
  habla a `http://agentguard:8000` con el token de `/run/secrets/agente_demo`, por REST o MCP
  (`/api/v1/mcp`). No lo sumes a otra red ni le pongas `network_mode` ni `extra_hosts`: cualquiera
  de esas cosas le abre una salida que no pasa por AgentGuard, y `verificar.sh` lo detecta.
- **Qué comprueba `verificar.sh`.** Que el agente llegue a AgentGuard, también con su token. Que
  **no** resuelva nombres públicos ni el de la base, y que no alcance una IP pública, la IP de
  metadatos de nube ni un servidor de prueba que levanta en el host. Que AgentGuard **sí** tenga
  salida, para que nada pase solo porque falta la red. Y, por SPEC-0010:
  - que el agente no resuelva el broker;
  - que el contenedor `app` no reciba ningún `AGENTGUARD_SECRETO_*`;
  - que AgentGuard alcance al broker;
  - que una acción con secreto funcione de punta a punta contra httpbin sin que el valor aparezca
    en la respuesta ni en los logs.

  Con el gestor de secretos (`-f gestor.yml`, SPEC-0011), además: que ni el agente ni `app`
  resuelvan `openbao`, que el broker sí lo alcance y lea de él, y que el `secret_id` no aparezca en
  los logs.

  Con la aprobación verificada (`-f aprobadores.yml`, SPEC-0014), además: que `app` no tenga
  `APROBADORES_CONFIG` ni el archivo, que el broker informe la verificación activa, y que un
  proceso principal comprometido (con el token de servicio de `app`) que pide `github.borrar_repo`
  directo al broker sin firma reciba `403` y quede en el log del broker.
  Con SPEC-0015, además: que anunciar y ejecutar sin firmar dé `403`, que la página se publique
  solo en `127.0.0.1` con su CSP, que el canal (8001) no se publique ni responda en el puerto de la
  página, y que el agente no alcance la página.

  Del canal (SPEC-0016): que AgentGuard llegue con su certificado, que el broker no responda en claro
  ni sin certificado de cliente, que ningún contenedor monte la clave de la CA y que un certificado
  renovado se tome sin reiniciar (el guion renueva los de `preparar.sh`; si pusiste los tuyos, no los
  toca).
- **Qué no cubre.** Es Docker en un solo host: en Kubernetes, el equivalente es una
  `NetworkPolicy` de egreso; en la nube, los grupos de seguridad. Tampoco aísla lo que el agente
  ejecute dentro de su contenedor (sandbox, SPEC-0005 D-03) ni limita la salida del propio
  AgentGuard más allá de su allowlist.

## Calidad y CI

Cada cambio entra a `main` por un pull request, y `main` está protegida: solo se integra con las
cinco verificaciones en verde y la rama al día.

```mermaid
flowchart LR
    A["commit"] -->|"pre-commit · gitleaks"| PR["Pull request"]
    PR --> C1["backend-tests<br/>ruff · mypy strict · pip-audit · bandit · pytest"]
    PR --> C2["frontend<br/>npm audit · tsc · pruebas · build"]
    PR --> C3["integracion<br/>pytest contra PostgreSQL real"]
    PR --> C4["imagen<br/>build · Trivy · arranque · contenido · red aislada"]
    PR --> C5["gitleaks<br/>historial completo"]
    C1 & C2 & C3 & C4 & C5 --> M["main protegida"]
```

Al integrar en `main`, otro flujo publica la [imagen](#imagen-publicada).

Cada funcionalidad parte de una especificación con historias, criterios de aceptación y decisiones:
ver [`docs/specs/`](docs/specs/). Las pruebas se nombran por el criterio que cubren
(`test_spec0002_e12_sin_clasificar_marca_incompleto_y_peor_caso`).

## Estructura

```
backend/
  app/
    main.py          crear_app(): monta los routers y el frontend
    core/            configuración, errores, salud, registro, tope, archivos estáticos
    base/            pool de PostgreSQL y migraciones (único que importa asyncpg)
    triada/          módulo 1: normalizar · reglas · clasificar · análisis · rutas
    agentes/         identidad de los agentes y límite por minuto, compartidos por los módulos
    secretos/        módulo 2: config · fuentes · petición · broker · ejecutor local y remoto · catálogo
    broker/          el broker aparte (python -m app.broker): credenciales, revalidación, límite
    pki/             certificados del canal: emitirlos y recargarlos sin reiniciar (SPEC-0016)
    egresos/         módulo 3: única salida de red · allowlist · DNS · DLP · limpieza · egreso web
    inyeccion/       módulo 4: sesiones (en Postgres) · contaminación · reglas de inspección · envoltorio
    aprobacion/      módulo 5: solicitudes · huella · boleto de un solo uso · aviso por webhook
    mcp/             servidor MCP: JSON-RPC · transporte · traducción al broker y al egreso web
    firma/           firma de quien aprueba (SPEC-0014/0015): WebAuthn · huella y desafío ·
                     aprobadores · anuncios y firmas en memoria del broker
    auditoria/       historial (SPEC-0023): recoge los logs de auditoría, agrupa, guarda y consulta
  db/postgres/       migraciones NNN_nombre.sql; la app las aplica al arrancar
  tests/             unitarias con dobles; integración marcada `integracion`
frontend/src/        React + TypeScript: página de estado y pantallas de los módulos
                     firma/: la página de firma del broker (SPEC-0015), sin React, otro build
config/              ejemplos de acciones del broker, allowlist de egresos, contención y aprobación
agente/             agente de referencia (cliente MCP, aparte de backend/) y batería de ataques
                     (SPEC-0012): agente_referencia/ · bateria/casos · bateria/contenido · config/
demo/                demo de un comando (SPEC-0024): su compose, su configuración y los pasos
docs/specs/          especificación, plan y tareas de cada funcionalidad
Dockerfile           imagen única (Node construye, Python sirve)
docker-compose.yml   app + broker + PostgreSQL local
despliegue/           red-aislada/: agente encerrado + AgentGuard + broker + Postgres, y su verificación
                     red-aislada/referencia.yml: el agente de referencia con un modelo local (SPEC-0012)
                     red-aislada/opinion.yml: la segunda opinión con ese modelo (SPEC-0013)
                     red-aislada/aprobadores.yml: el broker exige la passkey de quien aprueba, firmada
                     en su página (SPEC-0014, SPEC-0015)
                     openbao/: preparación del gestor de secretos de desarrollo (SPEC-0011)
```

## Licencia

[Apache 2.0](LICENSE). La excepción es [`.claude/skills/graphify`](.claude/skills/graphify/), una
skill de terceros tomada de [graphify](https://github.com/Graphify-Labs/graphify), que conserva su
autoría y su licencia. Las dependencias tienen las suyas.
