# SPEC-0010 — Plan

> Estado: **aprobado** (Alex, 2026-12-02) · Spec: [spec.md](spec.md) · Tareas: [tasks.md](tasks.md)

## Contexto técnico
- **`SecretBroker`** ([broker.py](../../../backend/app/secretos/broker.py)) hace hoy, en un solo
  método `ejecutar`, dos tipos de trabajo:

  | Trabajo | Necesita el secreto | Pasos |
  |---|---|---|
  | **Gobierno de la llamada** | no | identificar al agente, sesión y contención, permisos, límite por agente, validar parámetros, aprobación, ingerir la respuesta en la sesión, auditoría |
  | **Ejecución con credencial** | sí | obtener el secreto, `construir`, `salida.enviar` y limpiar la respuesta con las variantes |

  Solo la ejecución con credencial se mueve al broker. El gobierno de la llamada queda donde está.
- **Los secretos tocan otros tres lugares fuera del broker:**
  - `broker.preparar()` registra sus variantes en el DLP de la salida (`dlp.secreto_cargado`);
  - `EgresoWeb` limpia la respuesta web con `salida.dlp.sensibles`;
  - `notificar` (SPEC-0006 E13) arma y envía una acción.
- **`construir(accion, valores, None)` ya funciona sin secreto:** arma la misma petición sin la
  cabecera o query inyectada. `salida.revisar` mira solo la URL y `del_agente`, así que la
  revisión previa a la aprobación (SPEC-0006 E3) se puede hacer en el proceso principal sin el
  secreto.
- **El boleto de aprobación se consume antes de enviar** ([puerta.py:119](../../../backend/app/aprobacion/puerta.py#L119)).
  No cambia.
- **`arranque.py`** ya resuelve `_FILE`, limpia `/proc/self/environ` y endurece el proceso, pero
  hoy siempre lanza `app.main:crear_app`.
- **Sin dependencias nuevas:** FastAPI, httpx y Pydantic ya están, y las pruebas montan el broker
  con `httpx.ASGITransport`, sin abrir puertos.

## Estructura
```
backend/app/secretos/
  ejecutor.py          # NUEVO. Protocol Ejecutor + EjecutorLocal (hoy dentro de SecretBroker)
                       #        + EjecutorRemoto (habla con el broker por ClienteInterno)
  broker.py            # SecretBroker delega la ejecución en un Ejecutor; pierde la FuenteSecretos
  config.py            # + sección opcional "broker": {"max_por_minuto": 120}
backend/app/egresos/
  interno.py           # NUEVO. ClienteInterno: único otro archivo que importa httpx (RF-03)
  salida.py            # + FiltroSecretos: revisa y limpia secretos sin tenerlos (E13, E13b)
  dlp.py               # secreto_cargado deja de mirar variantes si hay filtro remoto
  web.py               # limpia con salida.filtro en vez de dlp.sensibles
backend/app/broker/    # NUEVO. El proceso del broker; nadie lo importa
  __init__.py          # público: crear_app_broker
  __main__.py          # `python -m app.broker` → arranque con la fábrica del broker
  servicio.py          # FastAPI: /interno/v1/acciones/{id}, /filtrar, /estado y /api/v1/health
  limite.py            # límite global por minuto (ventana deslizante en memoria)
backend/app/secretos/canal.py  # NUEVO. El protocolo que comparten los dos lados: rutas, token de
                               # servicio (largo mínimo, compare_digest) y modelos estrictos
backend/app/arranque.py  # + parámetro de fábrica y puerto; AGENTGUARD_BROKER_TOKEN en SENSIBLES
backend/app/main.py      # con SECRETOS_BROKER_URL arma EjecutorRemoto y FiltroRemoto
docker-compose.yml, despliegue/red-aislada/{compose.yml,preparar.sh,verificar.sh}
frontend/src/secretos.ts, paginas/Secretos.tsx   # modo, broker alcanzable, aviso integrado
```

**Dependencias:** `broker → {secretos, egresos}`; `secretos → egresos` (ya existe). Nadie
importa `app.broker`, y `test_spec0004_sistema.py` agrega esa regla.

## Decisiones de diseño

### P-01 — El corte va en un `Ejecutor`, no en una copia de `SecretBroker`
```python
class Ejecutor(Protocol):
    async def ejecutar(self, accion: Accion, valores: dict[str, Valor], agente: str) -> RespuestaExterna: ...
    async def notificar(self, accion: Accion, valores: dict[str, Valor]) -> RespuestaExterna: ...
    def nombres(self) -> frozenset[str]: ...          # secretos cargados (para /estado)
    async def estado(self) -> EstadoEjecutor: ...     # modo, alcanzable, avisos
```
- **`EjecutorLocal`:** es el código de hoy movido tal cual: fuente, `construir`, `salida.enviar`
  y `limpiar` con las variantes. Lo usan el modo integrado **y el propio proceso del broker**, así
  hay una sola implementación de la ejecución con credencial.
- **`EjecutorRemoto`:** manda `{agente, parametros}` y recibe la respuesta ya limpia. Traduce los
  códigos del broker a los mismos `Bloqueado`, `ErrorExterno` y `ErrorBroker` de hoy, para que
  `SecretBroker` no distinga entre los dos modos (E5).

`SecretBroker.ejecutar` no cambia en su orden: valida, revisa con su salida, pide aprobación y
después llama a `ejecutor.ejecutar`.

*Alternativa descartada:* un `SecretBroker` remoto completo. Duplicaría la contención y la
aprobación, o las sacaría del proceso que tiene la base y las sesiones.

### P-02 — El broker vuelve a validar todo
El servicio del broker recibe solo el id de la acción y los parámetros, y después:
1. carga **su** `SECRETOS_CONFIG`;
2. corre `validar_parametros`;
3. corre `EjecutorLocal.ejecutar` con su propia `Salida`, armada con **su** `EGRESOS_CONFIG`
   (allowlist, DLP con sus variantes, IP públicas).

El proceso principal no puede dirigir una credencial a otro host (E8). El broker ignora la
sección `agentes` de la configuración y no recibe tokens de agentes.

### P-03 — El DLP y la limpieza de secretos pasan por un `FiltroSecretos`
```python
class FiltroSecretos(Protocol):                  # en app/egresos (lo usa la salida)
    async def contiene(self, textos: Sequence[str]) -> bool: ...
    async def limpiar(self, cuerpo: bytes, cabeceras: Cabeceras) -> tuple[bytes, Cabeceras, bool]: ...
```
- **`FiltroLocal`** usa las variantes registradas, igual que hoy.
- **`FiltroRemoto`** llama a `POST /interno/v1/filtrar` con `{"operacion": "contiene"|"limpiar",
  ...}`. En el broker, `contiene` busca solo variantes completas: es la misma prueba
  `forma in texto` de hoy (E13).
- `Salida.revisar` agrega el hallazgo `dlp.secreto_cargado` después del DLP local. Esa regla siempre
  bloquea (`SIEMPRE_BLOQUEAN`).
- Si el broker no responde, `revisar` lanza `ErrorExterno(503)`: falla cerrado.

*Alternativa descartada:* mandar al proceso principal huellas HMAC de los secretos. Para detectar
un secreto dentro de un texto habría que calcular un HMAC por cada ventana de largo L en 1 MB, lo
que es caro, y además las huellas de secretos cortos admiten fuerza bruta.

### P-04 — Protocolo entre procesos
Todo va bajo `/interno/v1`, con `Authorization: Bearer <AGENTGUARD_BROKER_TOKEN>`, tope de 1 MB
(`TopePeticion`) y modelos Pydantic con `extra="forbid"` e `include_input=False`.

| Método y ruta | Cuerpo | Respuesta |
|---|---|---|
| `POST /acciones/{id}` | `{"agente": str ≤64, "parametros": {...}}` | `200 {"estado", "cabeceras": [[k,v]], "cuerpo_base64"}` ya limpio |
| `POST /filtrar` | `{"operacion": "contiene", "textos": [...]}` o `{"operacion": "limpiar", "cuerpo_base64", "cabeceras"}` | `{"contiene": bool}` o `{"cuerpo_base64", "cabeceras", "limpiado"}` |
| `GET /estado` | — | `{"secretos": [{"nombre", "cargado"}], "acciones": [...ids], "max_por_minuto", "error"}` |
| `GET /api/v1/health` (fuera de `/interno`) | — | `{"estado": "ok"}` (sin token: es la misma ruta que usa el healthcheck de la imagen) |

**Ajustes de la implementación** (aprobados con el PR):
- El aviso por webhook (SPEC-0006 E13) usa la misma ruta `/acciones/{id}` con el agente
  `agentguard`, sin una ruta `notificar` aparte.
- El token y los modelos viven en `app/secretos/canal.py`: los usan los dos lados, y el proceso
  principal no puede importar `app.broker`.
- Los errores del broker llevan `codigo` (`sin_secreto`, `bloqueado`, `externo`, `limite`,
  `desconocida`, `parametros`, `forma`, `token`, `sin_config`), así el proceso principal responde lo
  mismo que en modo integrado.
- Con el broker aparte, el proceso principal **siempre** revisa allowlist y DLP antes de mandar la
  acción, no solo cuando pide aprobación. Así lo bloqueado ni viaja y queda contado en
  `/egresos/estado`. Lo que solo detecta el broker (IP no pública) también se cuenta allí.

**Errores con el mismo `{"detail"}`:**

| Código | Cuándo |
|---|---|
| `401` | token inválido |
| `403` | bloqueado por egresos; el `detail` trae `resultado` y `reglas` |
| `404` | acción desconocida |
| `422` | parámetros inválidos, sin el valor |
| `429` | se pasó el límite global, con `Retry-After` |
| `502` / `504` | la API externa falló |
| `503` | falta el secreto o la configuración |

El proceso principal convierte una conexión rechazada o un tiempo agotado contra el broker en `503`
«Secret Broker no disponible», sin la URL (E6). El tope por llamada es el timeout de la acción más
5 s; para `/filtrar` y `/estado` son 5 s.

### P-05 — `ClienteInterno` en `app/egresos/interno.py`
Es un `httpx.AsyncClient` con:
- `trust_env=False` y sin redirecciones;
- una URL base fija de `SECRETOS_BROKER_URL`, con esquema `http` o `https` (D-03: la puerta a
  HTTPS queda abierta), sin credenciales y sin query;
- tope de 1 MB en la respuesta;
- el token en cada petición.

No pasa por la allowlist ni por el chequeo de IP públicas: el destino es interno a propósito y no lo
elige el agente.

`test_spec0003_httpx_solo_en_el_ejecutor` pasa a aceptar exactamente `salida.py` e `interno.py`,
con el motivo escrito en la prueba.

*Alternativa descartada:* meter el cliente en `salida.py`. Mezclaría la salida a Internet, que
tiene reglas, con un canal interno que no las tiene, y haría más difícil leer las garantías de la
salida.

### P-06 — Límite global en el broker
`limite.py` usa una ventana deslizante de 60 s, en memoria y con un solo worker.
- **Cuenta:** cada `/acciones` y cada `/filtrar`.
- **Valor:** `broker.max_por_minuto` en `SECRETOS_CONFIG`, entre 1 y 10 000 y 120 por defecto.
- **Al pasarse:** `429` con `Retry-After` (E11).

`/filtrar` cuenta aparte y con un cupo 10 veces mayor, porque lo dispara cada egreso web y no
debe ahogar a las acciones. Igual queda acotado como oráculo.

### P-07 — Arranque
- `arranque.principal(fabrica: str, puerto_por_defecto: int)`:
  - `app.arranque` llama con `app.main:crear_app` y 8000;
  - `app.broker.__main__` llama con `app.broker:crear_app_broker` y 8001.
- `AGENTGUARD_BROKER_TOKEN` se suma a `SENSIBLES` y llega por `_FILE` en los compose.
- El broker sale con código ≠ 0 si el token falta o tiene menos de 32 caracteres. En el proceso
  principal, un token inválido deja `EjecutorRemoto` sin configurar, y las acciones responden
  `503` con el motivo en `/estado`.
- **E2:** con `SECRETOS_BROKER_URL`, `main` crea una `FuenteEntorno` solo para retirar las
  variables. Las descarta y guarda solo los nombres para el aviso. Una prueba verifica que ningún
  objeto alcanzable desde la app guarda un `SecretStr`.

### P-08 — Salud y estado
- `EjecutorRemoto` implementa `Dependencia` (`nombre = "broker"`): `/health/dependencias` llama a
  `GET /api/v1/health` del broker (E7).
- `/secretos/estado` suma estos campos:
  - `modo` (`aparte` o `integrado`);
  - `broker` (`alcanzable`, `error`);
  - los avisos de E2, E4 y las acciones que no coinciden entre las dos configuraciones;
  - los secretos cargados según el broker.
- El estado del broker se pide con 5 s de tope y no rompe la pantalla si falla.

### P-09 — Compose
- **`docker-compose.yml`:** agrega el servicio `broker` (`command: ["-m", "app.broker"]`, ya que
  el *entrypoint* es `python`), con el mismo endurecimiento y sin `ports`.
  - `app` recibe `SECRETOS_BROKER_URL: http://broker:8001` y el token por `_FILE`.
  - `app` sigue leyendo el `.env` de hoy, que también lee `uvicorn` en desarrollo
    (`core/config.py`). `broker` lee un archivo nuevo, `.env.broker`, que lleva solo
    `AGENTGUARD_BROKER_TOKEN` y los `AGENTGUARD_SECRETO_*`.
  - **Lo único que cambia en el `.env` de desarrollo:** las líneas `AGENTGUARD_SECRETO_*` se mueven
    a `.env.broker`, y el token de servicio va en los dos. Si alguna queda en `.env`, aplica E2:
    se descarta y se avisa.
  - Plantilla versionada `.env.broker.example`, con su excepción en `.gitignore` (`.env.*` ya
    ignora el archivo real). Se documenta en `.env.example` y en el README.
  - Con `uvicorn --reload` (modo integrado), los secretos siguen en `.env`, como hoy.
- **`red-aislada`:** agrega una red `secretos` (`internal` + `inhibit_ipv4`) con solo `app` y
  `broker`. El broker queda en `secretos` y `salida`, y `preparar.sh` genera `broker_token`.

### P-10 — Pruebas en los dos modos
Una fixture `modo_broker` parametrizada (`integrado`, `aparte`) arma la app:
- **Integrado:** como hoy.
- **Aparte:** con `crear_app_broker(...)` montada en un `ASGITransport` que le pasa al
  `ClienteInterno`. El `MockTransport` de las APIs externas va al broker, no a `app`.

Las pruebas de SPEC-0003, 0006 y 0007 que ejecutan acciones usan la fixture (RF-05). Las de
egreso web, también, por E13 y E13b.

## Contratos
- **Variables nuevas:**

  | Variable | Dónde | Qué es |
  |---|---|---|
  | `SECRETOS_BROKER_URL` | `app` | URL del broker |
  | `AGENTGUARD_BROKER_TOKEN` (y `_FILE`) | `app` y `broker` | token de servicio |
  | `PORT` | `broker` | opcional; 8001 por defecto |

- **`SECRETOS_CONFIG`:** agrega la sección opcional `"broker": {"max_por_minuto": int}`. Una
  configuración sin esa sección sigue siendo válida.
- **`GET /api/v1/secretos/estado`:** agrega `modo`, `broker` y avisos nuevos. No quita campos.
- **API para agentes (REST y MCP):** sin cambios.

## Riesgos
| Categoría | Riesgo | Mitigación |
|---|---|---|
| Seguridad | El proceso principal comprometido usa acciones sin aprobación. | Es el riesgo residual que acepta la spec. Lo acotan el límite global, las acciones de alcance mínimo y la auditoría propia del broker. |
| Seguridad | `/filtrar` como oráculo de secretos. | Solo calzan secretos completos, la respuesta es sí o no y tiene límite por minuto. Un secreto de 8 o más caracteres no se adivina así. |
| Seguridad | El token de servicio viaja sin TLS. | Va solo por una red `internal` de dos contenedores; HTTPS se deja abierto (D-03). |
| Técnico | Las dos configuraciones se desalinean. | Avisos en `/estado` (caso borde) y la misma ruta de archivo montada en los dos servicios. |
| Rendimiento | Cada egreso web hace un salto más (`/filtrar`). | Es una red local; se mide la latencia (criterio < 20 ms p50). Los textos van juntos en una sola llamada. |
| Mantenibilidad | Pruebas en dos modos que duplican el tiempo. | Solo se parametrizan las que ejecutan acciones o egreso web; las demás corren una vez. |
| Operación | Con compose, los secretos se mueven de `.env` a `.env.broker`. | `.env.broker.example`, `.env.example`, el README y el aviso de E2 si alguno queda atrás. |

## Validación
1. **Unitarias:** `pytest`, con las pruebas en dos modos, y además pruebas nuevas
   `test_spec0010_*` para estos casos:
   - protocolo y token;
   - límite global;
   - un proceso principal hostil (URL o cabeceras extra que el broker rechaza);
   - E2: secretos en el proceso principal;
   - E6: broker caído;
   - E13 y E13b.
2. **Arquitectura:** nadie importa `app.broker`, `httpx` solo en `salida.py` e `interno.py`, y sin
   `SecretStr` alcanzable en modo aparte.
3. **Integración:** las pruebas existentes no cambian (el broker no usa la base).
4. **Imagen:** la capa `imagen` también arranca `python -m app.broker`, comprueba su `/health` y
   que salga sin token.
5. **Manual (guiada, la corre Alex):** `red-aislada` + `verificar.sh` con los chequeos de E16;
   una acción contra httpbin real con un secreto conocido, y buscar ese valor en el contenedor
   `app` (entorno, `docker inspect`, logs y memoria leída con `python`); medir la latencia con y
   sin broker aparte.
