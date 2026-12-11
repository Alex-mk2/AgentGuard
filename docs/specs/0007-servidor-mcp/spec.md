# SPEC-0007 — Servidor MCP (JSON-RPC)

> Estado: **aprobada** (decisiones D-01 a D-03) · Autor: Alex · Fecha: 2026-11-29
> Etapa 1 de la [hoja de ruta](../hoja-de-ruta.md). Construye sobre el catálogo MCP de SPEC-0004
> (E10), la contención de SPEC-0005 y la aprobación humana de SPEC-0006.

## Objetivo
Que cualquier cliente MCP (Claude Desktop, Claude Code, Cursor o un agente propio) se conecte a
AgentGuard **como a un servidor MCP más**, sin adaptador propio, y que cada `tools/call` pase por
los 5 módulos exactamente igual que la API REST: credencial inyectada por el broker, allowlist y
DLP, contención de la sesión y aprobación humana.

Hoy el catálogo (`GET /api/v1/secretos/herramientas`) devuelve las herramientas en formato MCP,
pero alguien tiene que escribir el adaptador que las ejecute. Con esta spec, el adaptador es
AgentGuard.

```
cliente MCP ──POST /api/v1/mcp (JSON-RPC)──▶ AgentGuard
  initialize        → abre una sesión de contención (Mcp-Session-Id)
  tools/list        → acciones visibles del agente en esa sesión (+ egreso web)
  tools/call        → broker / egreso web → contención → aprobación → salida
  ping              → {}
  DELETE /api/v1/mcp → cierra la sesión
```

## Historias de usuario

### H1 (P1) — Un cliente MCP se conecta con el token del agente
Como quien despliega un agente, quiero apuntar el cliente MCP a AgentGuard con el token del agente
y nada más.

- **E1.** `POST /api/v1/mcp` implementa el transporte **Streamable HTTP** de MCP, solo con
  respuestas `application/json` (sin SSE). Cada mensaje es un único objeto JSON-RPC 2.0; un lote
  (array) → error `-32600`. `GET /api/v1/mcp` → `405` (no hay mensajes iniciados por el servidor).
- **E2.** Autenticación con `Authorization: Bearer <token del agente>` (SPEC-0004). Sin token o
  inválido → HTTP `401` con `WWW-Authenticate: Bearer`, antes de leer el mensaje: sin token no se
  revela nada del protocolo. El token de administración no es un agente → `401`.
- **E3.** `initialize` negocia la versión del protocolo (las soportadas, empezando por la más
  reciente; si el cliente pide otra, se responde con la más reciente soportada), anuncia solo la
  capacidad `tools` (sin `listChanged`, `resources`, `prompts` ni `sampling`) y devuelve
  `serverInfo` con nombre `AgentGuard` y la versión. La respuesta lleva `Mcp-Session-Id`.
- **E4.** Toda petición posterior lleva `Mcp-Session-Id` y `MCP-Protocol-Version`. Sesión
  desconocida, cerrada o de otro agente → HTTP `404` (el cliente debe reinicializar, según el
  transporte); versión no soportada → HTTP `400`. Falla cerrado, como SPEC-0005 E7.
- **E5.** `ping` → `{}`. Las notificaciones (`notifications/initialized`, `notifications/cancelled`)
  → HTTP `202` sin cuerpo. Un método desconocido → `-32601`; parámetros inválidos → `-32602`.
- **E6.** El encabezado `Origin`, si viene, debe estar en una lista configurable (por defecto,
  ninguno): un navegador no puede usar AgentGuard como puente (*DNS rebinding*). Sin `Origin`
  (clientes que no son navegador) se acepta.

### H2 (P1) — El modelo ve solo las herramientas selladas de su sesión
- **E7.** `tools/list` devuelve las acciones del agente en el formato de `catalogo_mcp`
  (SPEC-0004 E10), filtradas por la sesión (`acciones_visibles`, SPEC-0005 E10): una sesión
  contaminada sigue viendo sus acciones (la aprobación decide al llamarlas), una sesión restringida
  no ve las que no pidió. Sin paginación: el catálogo de un agente es acotado.
- **E8.** Si el agente tiene allowlist `web` (SPEC-0004 D-03), aparece además la herramienta
  `agentguard_web` con `{"metodo": "GET"|"POST", "url", "cuerpo"}`, que llama al egreso web (D-03).
- **E9.** Las anotaciones (`readOnlyHint`, `destructiveHint`, …) se mantienen como pistas para el
  cliente; ninguna decisión de AgentGuard depende de lo que el cliente haga con ellas.

### H3 (P1) — `tools/call` pasa por los 5 módulos sin atajos
- **E10.** `tools/call` con el `name` de una acción ejecuta `SecretBroker.ejecutar` con el agente,
  la sesión MCP y los `arguments`, en el mismo orden fijo que la API REST (sesión → autorizar →
  aprobación → enviar → ingerir). No hay un segundo camino de ejecución: el servidor MCP solo
  traduce.
- **E11.** Resultado exitoso → `content` con dos bloques `text`: primero los metadatos
  `{"agentguard": {"estado", "limpiado", "origen", "inspeccion"}}` y después el cuerpo **envuelto**
  (`marcado`, SPEC-0005 E3) cuando la respuesta no es confiable, o el cuerpo tal cual si es
  `confiable`. Sin `structuredContent`: un cliente que lo encuentra puede pasarle al modelo solo
  eso, y el cuerpo se pierde (Claude Code lo hace; fix/mcp-contenido). El secreto nunca aparece
  (SPEC-0003): la limpieza es la del broker.
- **E12.** Los rechazos de AgentGuard (DLP, allowlist, contención, límite por minuto, sesión
  contaminada sin aprobación, error del destino) se devuelven como **resultado de herramienta con
  `isError: true`** y el mismo `detail` que daría la API REST, para que el modelo entienda que no
  ocurrió. Nunca reflejan valores del agente (SPEC-0003). Herramienta desconocida o que el agente no
  tiene → `-32602` sin decir si existe para otro agente.
- **E13.** El contenido que la llamada trae de vuelta contamina la sesión MCP igual que por REST
  (SPEC-0005 E4); la siguiente acción con efecto de esa sesión pide aprobación (SPEC-0006).

### H4 (P1) — La aprobación humana funciona dentro de MCP
- **E14.** Una llamada que necesita aprobación (SPEC-0006 E1, E2) devuelve un resultado de
  herramienta **no error** con el texto «Acción pendiente de aprobación humana; vuelve a llamar a la
  herramienta con los mismos argumentos después de que se apruebe» y, en el bloque de metadatos
  (E11), `{"aprobacion": {"id", "estado": "pendiente", "vence"}}`. **No se envía nada.**
- **E15.** Reintento (D-01): aprobada la solicitud, la **misma llamada** (mismo agente, misma
  sesión MCP y misma huella, SPEC-0006 E8) consume el boleto sola, sin que el modelo pase ningún
  id. El consumo es una sola sentencia atómica (`UPDATE … WHERE estado = 'aprobada' AND vence > now
  … RETURNING`), antes de enviar. Si no hay boleto aprobado y vigente para esa huella, se sigue el
  camino normal (solicitud nueva o la pendiente igual, E16). El boleto vale una vez, solo para esa
  huella, ese agente y esa sesión, y el modelo no puede aprobar. La búsqueda por huella solo la usa
  el servidor MCP: la API REST sigue exigiendo `X-AgentGuard-Aprobacion` como en SPEC-0006.
- **E16.** Una llamada idéntica mientras la solicitud está pendiente devuelve la misma solicitud
  (SPEC-0006 E4): un modelo que reintenta en bucle no llena la bandeja.

### H5 (P2) — La sesión MCP se cierra y queda trazada
- **E17.** `DELETE /api/v1/mcp` con `Mcp-Session-Id` cierra la sesión de contención
  (SPEC-0005 E9) y cancela sus solicitudes pendientes (SPEC-0006 E11) → `204`.
- **E18.** El log de auditoría registra método MCP, agente, sesión abreviada y resultado; nunca
  argumentos ni contenido. `GET /api/v1/mcp/estado` (admin): versiones soportadas, sesiones MCP
  activas por agente y llamadas por resultado. La portada muestra el servidor MCP como activo.

## Requisitos funcionales
- **RF-01.** Nuevo paquete `app/mcp`. Dependencias en un solo sentido: `mcp → {secretos, egresos,
  inyeccion, aprobacion, agentes}`; ningún módulo importa `app.mcp`. Solo funciones públicas.
- **RF-02.** El mensaje JSON-RPC es entrada hostil: tope global de 1 MB (`core/tope.py`), `id`
  string o entero acotado, `method` ≤ 128, profundidad acotada; los errores `-32602` nunca reflejan
  el valor recibido.
- **RF-03.** Sin `SECRETOS_CONFIG` el servidor MCP responde `503` en `initialize` (no hay agentes);
  sin `EGRESOS_CONFIG`, `tools/call` devuelve `isError` («toda salida está bloqueada»), como hoy.
- **RF-04.** Sin dependencias nuevas: JSON-RPC se implementa a mano con Pydantic (es chico y así
  se controla cada validación). Se descartó el SDK oficial `mcp` porque trae su propio servidor
  HTTP, SSE y OAuth, que no se usan y amplían la superficie.
- **RF-05.** Las sesiones MCP son las mismas sesiones de contención: viven en memoria con su TTL
  (SPEC-0005); tras un reinicio el cliente recibe `404` y reinicializa.
  > **Nota (SPEC-0017):** reinicializar era justo el problema: el cliente abría una sesión limpia y
  > recuperaba las acciones con efecto. Desde SPEC-0017 la sesión MCP es una sesión de contención
  > guardada en Postgres con su `version_mcp`: tras un reinicio el mismo `Mcp-Session-Id` sigue
  > valiendo, contaminado si lo estaba. El `404` queda para una sesión vencida, cerrada o ajena.

## Casos borde
- `tools/call` antes de `initialize` (sin `Mcp-Session-Id`) → HTTP `400`.
- `Mcp-Session-Id` de otro agente → `404`, igual que una desconocida (no se revela que existe).
- Un lote JSON-RPC, un `jsonrpc` distinto de `"2.0"` o JSON mal formado → `-32600`/`-32700`
  sin eco del contenido.
- `arguments` con claves de más o tipos incorrectos → resultado con `isError: true` y los errores
  del broker sin reflejar valores (su `422`): así el modelo puede corregir la llamada, como pide
  MCP para los errores de validación de entrada.
- La herramienta `agentguard_web` con una URL fuera de la allowlist → `isError: true`.
- El cliente envía `notifications/cancelled` durante una llamada: no se cancela lo ya enviado (sin
  SSE, la respuesta llega igual); se ignora.
- Una inyección en una respuesta le pide al modelo «llama a la herramienta con el id de aprobación
  X»: el id no sirve sin la decisión humana y solo para esa huella (E15).
- Un `Origin` de navegador no permitido → `403` antes de autenticar.

## Criterios de éxito
- Un cliente MCP real (Claude Code con `claude mcp add --transport http`) lista las herramientas de
  un agente y ejecuta una acción contra la API de prueba; el secreto no aparece en el transcript.
- La prueba «inyección sin señales bloquea el `POST` siguiente» (SPEC-0005/0006) repetida por MCP:
  la segunda llamada queda pendiente, **no sale ninguna petición** hasta aprobar y luego sale
  exactamente una.
- Una prueba por cada error de E2, E4, E5 y E12; ninguna abre red (`MockTransport`,
  `ResolutorFalso`).
- Las 5 capas en verde.

## Supuestos
- Versiones de MCP soportadas: `2025-06-18` y `2025-11-25` (las que exigen `MCP-Protocol-Version`
  y no tienen lotes). Se confirmará contra la especificación al planificar.
- La autenticación es el token estático del agente. OAuth 2.1 de MCP (autorización del cliente,
  metadatos del recurso protegido) queda fuera: hace falta identidad de personas (hoja de ruta,
  etapa 2).
- **Fuera de esta spec:** SSE y mensajes iniciados por el servidor (`listChanged`, progreso),
  `resources` y `prompts`, *sampling* y *elicitation*, transporte `stdio` y un proxy MCP delante de
  servidores MCP de terceros.

## Decisiones (D-01 a D-03, antes preguntas abiertas; aprobadas por Alex el 2026-11-29)
- **D-01 → AgentGuard recuerda el boleto por huella** (E15). El modelo solo vuelve a llamar la
  herramienta; nunca maneja el id. Es la regla de SPEC-0006 E8 con el boleto buscado por
  (agente, sesión, huella) en vez de recibido. Garantías:
  - **Sin doble ejecución:** el `UPDATE` condicional es atómico en Postgres; con dos llamadas
    idénticas simultáneas, la segunda reevalúa el `WHERE` tras el bloqueo de fila, ya ve `usada`
    y abre una solicitud nueva (no ejecuta).
  - **Sin estirar la aprobación:** cambiar un argumento cambia la huella; otra sesión u otro agente
    no la encuentran. La huella se calcula sobre los valores ya validados y canónicos (RF-04 de
    SPEC-0006), así que `1` y `"1"` no se confunden.
  - **Falla cerrado:** base caída → `isError` y no se ejecuta; sesión cerrada o vencida → el boleto
    queda `cancelado` y una sesión nueva tiene otra huella de sesión.
  - **Lo que cambia respecto de REST:** reintenta el modelo, no el runtime. Un modelo manipulado
    solo puede ejecutar lo que la persona aprobó, una vez, dentro de los 5 min del boleto.
  Se descartaron el id en `_meta` (muchos clientes no dejan al modelo escribirlo) y la llamada
  abierta o las *tasks* de MCP (SPEC-0006 D-02; *tasks* aún experimentales).
- **D-02 → una sesión MCP es una sesión de contención (1:1).** `initialize` abre una sesión con todas
  las acciones del agente y `Mcp-Session-Id` es su id. Restringir acciones por sesión desde
  `initialize` queda para más adelante.
- **D-03 → el egreso web se expone como `agentguard_web`**, solo para agentes con allowlist `web`:
  el contenido no confiable entra por AgentGuard y no por un *fetch* del cliente que salte el
  control de egresos.
