# SPEC-0007 — Plan

> Estado: **aprobado** (Alex, 2026-11-29) · Spec: [spec.md](spec.md)

## Contexto técnico
- **Sin dependencias nuevas** (spec RF-04). JSON-RPC 2.0 y el transporte Streamable HTTP se
  implementan con FastAPI + Pydantic; `json` y `secrets` de la biblioteca estándar.
- **Sin migraciones.** El boleto por huella (D-01) usa la tabla `aprobaciones` tal cual: ya guarda
  `agente`, `sesion` (SHA-256), `huella`, `estado` y `vence`.
- **Sin cambio visible en REST.** El broker y el egreso web ganan un parámetro opcional que solo el
  servidor MCP pasa; con su valor por defecto todo sigue como en SPEC-0006.
- **Versiones de MCP:** `2025-11-25` (preferida) y `2025-06-18`. Ambas sin lotes y con
  `MCP-Protocol-Version` en cada petición posterior a `initialize`. `2025-03-26` y anteriores
  quedan fuera: exigen aceptar lotes.

## Estructura

Dependencias: `mcp → {secretos, egresos, inyeccion, aprobacion, agentes}`; nadie importa `app.mcp`.
`app/mcp` no importa `httpx` ni `asyncpg`: toda la red y la base pasan por los módulos de siempre.
La prueba de arquitectura de SPEC-0004 (`test_spec0004_sistema.py`) se amplía con el paquete.

```
backend/app/mcp/                  servidor MCP (nuevo)
  __init__.py                     exporta ServidorMcp, crear_servidor_mcp, router
  protocolo.py                    modelos Pydantic de JSON-RPC (Peticion, Notificacion), códigos de
                                  error, versiones soportadas y negociación; sin FastAPI
  herramientas.py                 tools/list (catalogo_mcp + agentguard_web) y la traducción de
                                  RespuestaAccion / ErrorBroker / ErrorEgreso / Pendiente a un
                                  resultado de herramienta (content, isError)
  servidor.py                     ServidorMcp: initialize, ping, tools/list, tools/call, cerrar,
                                  estado y contadores; recibe broker, egreso web, contención y
                                  registro de agentes por constructor (sin app.state)
  rutas.py                        POST/GET/DELETE /mcp y GET /mcp/estado: Origin, autenticación,
                                  cabeceras de sesión y versión; códigos HTTP del transporte
backend/app/aprobacion/
  almacen.py                      Almacen.consumir_por_huella + AlmacenPostgres (abajo)
  puerta.py                       exigir(..., por_huella: bool = False)
backend/app/secretos/broker.py    ejecutar(..., por_huella=False) → _aprobar → puerta.exigir
backend/app/egresos/web.py        pedir(..., por_huella=False) → _aprobar → puerta.exigir
backend/app/core/config.py        mcp_origenes (MCP_ORIGENES, lista separada por comas; vacía)
backend/app/main.py               crea ServidorMcp y agrega su router antes del frontend
backend/tests/dobles/aprobaciones.py   AlmacenMemoria.consumir_por_huella (mismo contrato)
backend/tests/mcp_util.py         cliente de prueba: initialize + cabeceras + helpers de llamada
frontend/src/mcp.ts (+ .test.ts)  estado del servidor MCP para el panel de inicio
frontend/src/paginas/…            tarjeta «Servidor MCP» en el inicio: URL, versiones, sesiones
.env.example, README, context.md  MCP_ORIGENES; cómo conectar un cliente; fila nueva en §1 y §2
```

## Decisiones de diseño

### 1. El servidor MCP solo traduce (spec E10)
`tools/call` llama a `SecretBroker.ejecutar(token, accion, {"parametros": arguments}, sesion,
por_huella=True)` o a `EgresoWeb.pedir(token, arguments, sesion, por_huella=True)`. No hay
validación ni ejecución propias: el orden sesión → autorizar → límite → validar → aprobación →
enviar → ingerir es el del broker. Pasar el token (y no el `Agente`) evita un segundo camino de
autenticación; cuesta una búsqueda en un dict por llamada.

*Alternativa descartada:* que `app/mcp` llame a la salida y a la contención por su cuenta. Duplica el
orden de seguridad y lo deja divergir.

### 2. Boleto por huella (D-01)
`Puerta.exigir` con `por_huella=True` y sin boleto intenta, **antes** de crear la solicitud:

```sql
UPDATE aprobaciones SET estado = 'usada', usada = $4
 WHERE id = (SELECT id FROM aprobaciones
              WHERE agente = $1 AND sesion = $2 AND huella = $3
                AND estado = 'aprobada' AND vence > $4
              ORDER BY decidida LIMIT 1
              FOR UPDATE)
   AND estado = 'aprobada'
RETURNING id
```

- `FOR UPDATE` en la subconsulta + `estado = 'aprobada'` repetido afuera: si dos llamadas compiten,
  la segunda espera el bloqueo de la fila, la reevalúa, la ve `usada` y no actualiza nada; sigue el
  camino normal y queda **pendiente**, nunca ejecuta dos veces.
- `LIMIT 1`: si la misma huella tuviera dos boletos aprobados (p. ej. uno pedido por REST en la misma
  sesión), cada llamada consume uno; nunca dos a la vez.
- Si devuelve fila → auditoría `boleto-usado` y sigue a enviar. Si no → solicitud nueva o la
  pendiente igual (E16). Con la base caída, `ServicioNoDisponible` → `isError`.
- `por_huella` solo lo pasa el servidor MCP. Por REST, una llamada sin cabecera sigue creando la
  solicitud aunque exista un boleto aprobado (SPEC-0006 E8 sin cambios).

`AlmacenMemoria` lo implementa sin `await` entre buscar y marcar `usada` (atómico en el bucle de eventos, como su `consumir`).

### 3. Sesión MCP = sesión de contención (D-02)
`initialize` → `Contencion.abrir(agente, None, None)` → `Mcp-Session-Id = sesion.id` (24 bytes
urlsafe: ASCII visible, como exige el transporte). Después, `Contencion.sesion(agente, id)`:
`SesionDesconocida` (incluida la de otro agente) → HTTP `404`. Nunca se llama con `None`: sin
`Mcp-Session-Id` fuera de `initialize` → `400`, así no cae en la sesión implícita del agente.
`DELETE` → `Contencion.cerrar(id, agente)`, que ya cancela las pendientes por el aviso de cierre.

`ServidorMcp` guarda `{id_sesion: (agente, versión)}` para la versión negociada y el estado; se
poda con `Contencion.al_cerrar`, que ya admite varios observadores.

### 4. Transporte y errores
| Situación | Respuesta |
|---|---|
| `Origin` presente y no está en `MCP_ORIGENES` | HTTP `403`, antes de autenticar |
| Sin token / token inválido / token de admin | HTTP `401` + `WWW-Authenticate: Bearer` |
| Cuerpo no JSON | HTTP `400` + JSON-RPC `-32700` (id `null`) |
| Array (lote), `jsonrpc ≠ "2.0"`, forma inválida | HTTP `400` + `-32600` (id `null`), sin eco |
| Sin `Mcp-Session-Id` fuera de `initialize` | HTTP `400` |
| Sesión desconocida o ajena | HTTP `404` |
| `MCP-Protocol-Version` no soportada | HTTP `400`; ausente → la negociada en la sesión |
| Notificación o respuesta del cliente | HTTP `202` sin cuerpo |
| Método desconocido | `-32601` · Herramienta desconocida o ajena: `-32602` (mismo texto) |
| `SECRETOS_CONFIG` ausente o inválido | `initialize` → HTTP `503` |
| `Contenida 429` al abrir sesión | HTTP `429` |
| `GET /mcp` | HTTP `405` + `Allow: POST, DELETE` |

Dentro de `tools/call`, todo `ErrorBroker`/`ErrorEgreso` (403, 409, 422, 429, 502, 503, 504) →
`isError: true`, `content` con los metadatos `{"agentguard": {"estado": <código>}}` y el `detail`
como texto; el
`422` incluye la lista `loc/msg/type` del broker, que ya no refleja valores. `Pendiente` → resultado
no error con la solicitud (E14). `ServicioNoDisponible` dentro de la llamada → `isError` con el
mensaje de 503. Cualquier otra excepción sube al manejador de 500 con `id_error`.

### 5. Resultado de herramienta (E11)
```json
{"content": [
   {"type": "text", "text": "{\"agentguard\": {\"estado\": 200, \"limpiado\": false, \"origen\": \"no_confiable\"}}"},
   {"type": "text", "text": "<marcado o cuerpo>"}],
 "isError": false}
```
El segundo texto es `marcado` cuando existe (respuesta no confiable, ya envuelta por la
contención); si no, el cuerpo serializado como JSON o `cuerpo_base64` con un aviso de binario; si
está vacío, no hay segundo bloque. No se declara `outputSchema`: el contenido del destino no tiene
forma fija. `inspeccion` (señales) va en los metadatos solo con ids y conteos, como en REST.

**Sin `structuredContent` (fix/mcp-contenido).** La versión inicial ponía los metadatos ahí y el
cuerpo en `content`. MCP trata `structuredContent` como el resultado completo y `content` como su
copia en texto, así que Claude Code le pasaba al modelo solo los metadatos y la página nunca
llegaba. Los metadatos van primero para que el contenido no confiable, que viene después y
envuelto, no pueda hacerse pasar por ellos.

### 6. Origin (E6)
`MCP_ORIGENES` separado de `FRONTEND_ORIGIN`: el dashboard y un cliente MCP en navegador son cosas
distintas. Por defecto vacío: cualquier `Origin` se rechaza, sin `Origin` se acepta (CLI y
escritorio no lo envían). El CORS existente no cambia; `/mcp` no necesita CORS para clientes no
navegador.

## Modelo de datos
Sin cambios en Postgres. En memoria, `ServidorMcp`:
- ~~`sesiones: dict[str, SesionMcp]` (`agente`, `version`, `abierta`).~~ Desde SPEC-0017 no hay
  diccionario: la sesión MCP es una sesión de contención con `version_mcp`, guardada en Postgres.
- `contadores: Counter[str]` por resultado (`ok`, `error`, `pendiente`, `boleto`), para `/mcp/estado`.

## Contratos
- `POST /api/v1/mcp` — cuerpo JSON-RPC; `Accept` debe incluir `application/json` (si no, `406`);
  respuesta `application/json`.
- `DELETE /api/v1/mcp` — `Mcp-Session-Id`; `204`, o `404` si no existe o es ajena.
- `GET /api/v1/mcp/estado` (admin) —
  `{"versiones": [...], "sesiones": {"<agente>": n}, "llamadas": {"ok": n, ...}, "origenes": n}`.
- `initialize` →
  `{"protocolVersion", "capabilities": {"tools": {}}, "serverInfo": {"name": "AgentGuard",
  "version"}, "instructions": "<una línea: las herramientas pasan por AgentGuard; las acciones
  pendientes se reintentan con los mismos argumentos tras la aprobación>"}`.

## Reglas del proyecto
- Módulo por dominio, se exporta solo lo público, router antes del frontend: sí.
- Red solo en `app/egresos/salida.py`, `asyncpg` solo en `app/base`: sí (prueba de arquitectura).
- Entrada hostil: tope de 1 MB global; modelos con `max_length` en `method`, `id`, nombre de
  herramienta; `arguments` como dict con profundidad acotada (lo vuelve a validar el broker);
  `include_input=False`.
- Sin IA en las decisiones: sí; nada nuevo decide.
- Excepción justificada: ninguna.

## Riesgos
| Categoría | Riesgo | Mitigación |
|---|---|---|
| Seguridad | El modelo reintenta, no el runtime (D-01) | Huella atada a agente y sesión; boleto de un uso y 5 min |
| Seguridad | Un navegador usa AgentGuard como puente | `Origin` rechazado por defecto (E6) |
| Seguridad | `Mcp-Session-Id` es una capacidad | Atada al agente del token: robarla sin el token no sirve (`404`) |
| Técnico | Clientes MCP con versiones viejas | Negociación devuelve la más reciente; se documenta en el README |
| Rendimiento | Ninguno nuevo | Una búsqueda en dict por llamada; el resto es el camino REST |
| Mantenibilidad | El protocolo cambia | `protocolo.py` aislado; versiones en una constante |

## Guía de validación
1. `pytest` (unitarias con dobles) y `pytest -m integracion` (consumo por huella contra Postgres,
   incluida la carrera con dos conexiones).
2. Manual con `curl`: `initialize` → `tools/list` → `tools/call` contra httpbin con la imagen
   endurecida; el secreto no aparece en la respuesta ni en los logs.
3. Manual con Claude Code: `claude mcp add --transport http agentguard http://localhost:8000/api/v1/mcp
   --header "Authorization: Bearer <token>"`; listar, llamar, contaminar con una página, ver la
   acción pendiente, aprobar en `/modulos/aprobacion` y volver a llamar: sale exactamente una vez.
4. Las 5 capas en verde.
