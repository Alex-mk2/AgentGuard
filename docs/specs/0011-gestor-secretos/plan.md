# SPEC-0011 — Plan

> Estado: **aprobado** (Alex, 2026-12-02) · Spec: [spec.md](spec.md) · Tareas: [tasks.md](tasks.md)

## Contexto técnico
- **El broker aparte ya es el único con credenciales** (SPEC-0010). `crear_app_broker`
  ([servicio.py](../../../backend/app/broker/servicio.py)) arma
  `EjecutorLocal(FuenteEntorno(entorno), salida)`. Esta spec cambia solo esa fuente: el proceso
  principal, el agente y las acciones no se enteran.
- **`FuenteSecretos`** ([fuentes.py](../../../backend/app/secretos/fuentes.py)) tiene dos métodos:
  `async obtener(nombre)` y `nombres()`. `obtener` ya es asíncrono, así que una lectura por red
  entra sin cambiar la interfaz.
- **`EjecutorLocal.formas()`** ([ejecutor.py](../../../backend/app/secretos/ejecutor.py)) calcula las
  variantes de todos los secretos **una sola vez** y las registra en el DLP. Con rotación eso ya no
  alcanza: el valor nuevo tiene que sumarse (E6). Es el único cambio fuera de la fuente nueva.
- **`dlp.registrar_sensibles`** solo suma, nunca quita: el valor anterior sigue bloqueado sin hacer
  nada más (E6).
- **`ClienteInterno`** ([interno.py](../../../backend/app/egresos/interno.py)) ya tiene las
  garantías que pide E3 (sin proxies, sin redirecciones, tope, errores sin URL), pero fija el
  `Authorization: Bearer` del broker. El gestor usa `X-Vault-Token`.
- **Los secretos declarados ya están en `SECRETOS_CONFIG`:** cada acción dice su `secreto`. Es la
  lista de qué leer del gestor; no hace falta repetirla.
- **Sin dependencias nuevas de Python.** El API de Vault es HTTP + JSON; httpx ya está. El gestor de
  desarrollo es la imagen `openbao/openbao`, solo en el compose de ejemplo.

## Estructura
```
backend/app/secretos/
  vault.py             # NUEVO. FuenteVault: login AppRole, renovación, caché por secreto,
                       #        lectura única concurrente, espera tras falla, estado
  fuentes.py           # + protocolo opcional FuenteRotativa (version) y crear_fuente(...)
  ejecutor.py          # formas() suma variantes cuando cambia la versión de la fuente
  canal.py             # InformeBroker + campo "fuente" (tipo, alcanzable, lecturas, no_leidos)
  config_vault.py      # NUEVO. Modelo estricto de SECRETOS_VAULT_CONFIG
backend/app/egresos/
  interno.py           # ClienteInterno generalizado: cabeceras por cliente o por petición,
                       # nombre de la variable en los errores, http solo a localhost o con permiso
backend/app/broker/servicio.py   # elige la fuente, la inicia en el ciclo de vida, estado
backend/app/arranque.py          # + AGENTGUARD_VAULT_ROLE_ID y AGENTGUARD_VAULT_SECRET_ID en SENSIBLES
backend/app/secretos/rutas.py    # /estado pasa el campo "fuente" del broker
frontend/src/secretos.ts, paginas/Secretos.tsx   # fuente, gestor alcanzable, últimas lecturas
config/vault.ejemplo.json
despliegue/openbao/iniciar.sh    # NUEVO. AppRole + política + secretos de prueba (solo desarrollo)
docker-compose.override.ejemplo.yml   # + servicio openbao (comentado, modo desarrollo)
despliegue/red-aislada/{compose.yml,verificar.sh}   # + perfil "gestor" con red solo del broker
```

**Dependencias:** sin cambios. `vault.py` vive en `secretos` y usa `app.egresos` (ya permitido).
Ningún archivo nuevo importa `httpx` (RF-06).

## Decisiones de diseño

### P-01 — `FuenteVault` implementa `FuenteSecretos` y suma un ciclo de vida
```python
class FuenteVault:
    async def obtener(self, nombre: str) -> SecretStr | None   # caché → gestor → None (falla cerrado)
    def nombres(self) -> frozenset[str]        # declarados con la última lectura correcta
    version: int                               # sube cada vez que entra un valor distinto
    async def iniciar(self) -> None            # login + lectura de todos (E7), tarea de renovación
    async def cerrar(self) -> None             # cancela la tarea y cierra el cliente
    def estado(self) -> EstadoFuente           # sin valores ni rutas (E11)
```
- **Lectura** (`obtener`):
  1. Si la caché está vigente (< `ttl_s`), devuelve el valor.
  2. Si el secreto falló hace menos de 5 s, devuelve `None` sin ir al gestor (E10).
  3. Si no, lee `GET /v1/<mount>/data/<ruta>` y toma `data.data[<clave>]`. Una sola lectura por
     secreto a la vez: las demás esperan la misma (`asyncio.Lock` por nombre, y al obtenerlo se
     vuelve a mirar la caché).
  4. Si falla (red, 4xx, 5xx, JSON inválido, clave ausente, valor corto o con saltos de línea),
     **borra** el valor en caché y devuelve `None`: la acción responde `503` (E8, D-03).
- **`nombres()`** devuelve los declarados cuya última lectura salió bien. `SecretBroker` lo usa
  (por `tiene_secreto`) para avisar antes de pedir aprobación; si la caché vence y la relectura
  falla, el nombre sale de la lista.
- **El reloj se inyecta** (`reloj: Callable[[], float] = time.monotonic`): las pruebas de
  vencimiento y rotación no duermen.

*Alternativa descartada:* cambiar `FuenteSecretos` para que devuelva el valor con su vencimiento.
Obligaría a tocar `FuenteEntorno`, `EjecutorLocal` y sus pruebas sin ganar nada: el vencimiento es
un asunto interno de la fuente.

### P-02 — El canal al gestor reutiliza `ClienteInterno` (RF-06)
`ClienteInterno` pasa a recibir las cabeceras fijas en el constructor, en vez del token del broker,
y `pedir` acepta cabeceras extra por petición (el `X-Vault-Token`, que cambia al renovarse).
- `validar_url(url, variable, http_local)`:
  - el mensaje de error nombra la variable (`SECRETOS_BROKER_URL` o `vault.url`), nunca el valor;
  - para el gestor exige `https`, salvo hacia `localhost`/`127.0.0.1` o con
    `SECRETOS_HTTP_LOCAL=true` (E3). El canal al broker sigue aceptando `http` (SPEC-0010 D-03).
- Para `https` con una CA propia: `ca` opcional en la configuración, una ruta de archivo PEM que
  se pasa a `verify`. Sin ella, las CA del sistema.
- Tope de 64 KB por respuesta del gestor (un secreto KV no necesita más) y 5 s de tiempo.
- `CanalCaido` sigue sin detalles: ni URL, ni ruta, ni token.

`test_spec0003_httpx_solo_en_el_ejecutor` no cambia: siguen siendo `salida.py` e `interno.py`.

*Alternativa descartada:* un tercer archivo con httpx (`gestor.py`). Duplicaría las garantías del
canal interno, que son exactamente las mismas.

### P-03 — Configuración: un archivo solo del broker
La fuente se elige con `SECRETOS_FUENTE` (`entorno` por defecto, o `vault`; RF-02). Con `vault`,
`SECRETOS_VAULT_CONFIG` apunta a un JSON que monta **solo** el broker:
```json
{
  "url": "https://openbao:8200",
  "mount": "agentguard",
  "ttl_s": 300,
  "ca": null,
  "rutas": { "github_token": { "ruta": "github", "clave": "token" } }
}
```
- **Qué se lee:** los `secreto` de las acciones de `SECRETOS_CONFIG` (la lista ya existe). Por
  convención, `github_token` se lee de `<mount>/data/github_token`, clave `valor`. `rutas` es
  opcional y solo cambia esa convención para un nombre.
- **Validación estricta** (`extra="forbid"`): `ttl_s` de 10 a 3 600; `mount` y `ruta` sin `..`,
  sin `/` inicial y con `[a-zA-Z0-9_/-]`; una ruta para un nombre que ninguna acción usa es un
  aviso, no un error.
- **Configuración inválida o faltante con `SECRETOS_FUENTE=vault`:** el broker arranca sin
  secretos, con el motivo en `/estado` (igual que hoy sin `SECRETOS_CONFIG`). Nunca cae a la fuente
  de entorno: eso haría ambiguo de dónde sale cada valor (E1).
- **E1:** con `vault`, el broker igual crea una `FuenteEntorno` para **retirar** los
  `AGENTGUARD_SECRETO_*` del entorno, la descarta y avisa solo con los nombres (como SPEC-0010 E2).

*Alternativa descartada:* una sección `fuente` dentro de `SECRETOS_CONFIG`. Ese archivo también lo
lee el proceso principal, y las rutas del gestor son configuración del broker (E11).

### P-04 — AppRole y renovación del token
- `AGENTGUARD_VAULT_ROLE_ID` y `AGENTGUARD_VAULT_SECRET_ID` (con sus `_FILE`) se suman a
  `SENSIBLES` en `arranque.py`: pasan por el `memfd` y no quedan en `/proc/self/environ` (E2).
  `FuenteVault` los guarda como `SecretStr` y los retira del entorno al leerlos.
- **Login:** `POST /v1/auth/approle/login` → `auth.client_token` (en un `SecretStr`),
  `auth.lease_duration` y `auth.renewable`.
- **Una tarea de fondo** (creada en `iniciar`, cancelada en `cerrar`):
  - renueva con `POST /v1/auth/token/renew-self` a los 2/3 de la vida del token;
  - si no es renovable, si la renovación falla o el gestor responde `403`, vuelve a hacer login;
  - si el login falla, espera 1, 2, 4… hasta 60 s entre intentos (caso borde del `secret_id`
    vencido) y el estado queda «gestor: sin acceso».
- **Lectura con `403`** (token revocado a mano): cuenta como falla de ese secreto y despierta a la
  tarea para que haga login de nuevo, sin esperar a la renovación.

### P-05 — El DLP suma los valores nuevos (E6, RF-04)
`EjecutorLocal.formas()` deja de calcular una sola vez:
```python
version = getattr(self.fuente, "version", 0)       # FuenteEntorno no la tiene: siempre 0
if self._formas is None or version != self._version:
    nuevas = variantes de cada nombre() con obtener()
    self._todas |= nuevas                           # nunca se quita una variante
    self.salida.dlp.registrar_sensibles(nuevas)
```
- La unión guarda también las variantes de valores ya rotados: la respuesta que traiga uno viejo
  se limpia (E6), igual que el DLP lo bloquea.
- `formas()` usa `obtener`, que con caché vencida va al gestor. Para que `/filtrar` nunca espere al
  gestor (E9), `formas()` lee solo la caché: `FuenteVault` expone `en_cache(nombre)` y el
  ejecutor la prefiere si existe (`FuenteRotativa`, protocolo opcional junto a `FuenteSecretos`).
- `FuenteEntorno` y el modo integrado no cambian de comportamiento: su versión es siempre 0.

### P-06 — Estado sin rutas ni valores (E11, E12)
`InformeBroker` suma un campo opcional (un broker viejo sigue siendo válido para el principal):
```json
"fuente": {
  "tipo": "vault",
  "alcanzable": true,
  "error": null,
  "lecturas": { "demo_token": "2026-12-02T23:50:01Z" },
  "no_leidos": ["github_token"]
}
```
- `error` es un texto fijo («sin acceso», «no responde», «configuración inválida»), nunca el
  cuerpo del gestor.
- Con la fuente de entorno: `{"tipo": "entorno", "alcanzable": null, ...}`.
- `/api/v1/secretos/estado` lo pasa tal cual y la pantalla Secretos lo muestra. En modo integrado
  el tipo es siempre `entorno`.
- `/health/dependencias` no cambia (E12).

### P-07 — Gestor de desarrollo y red aislada (E13, E14)
- **`docker-compose.override.ejemplo.yml`:** un servicio `openbao` comentado, con
  `openbao/openbao` fijado por versión y digest, `server -dev`, sin `ports`, y un aviso en claro de
  que el modo desarrollo guarda todo en memoria y no es para producción.
- **`despliegue/openbao/iniciar.sh`** (lo corre quien despliega, una vez por arranque del gestor):
  1. activa `kv-v2` en `agentguard/` y `approle`;
  2. crea la política `agentguard-broker` (solo `read` sobre `agentguard/data/*`);
  3. crea el rol con `token_ttl=15m`, `token_max_ttl=1h`, `secret_id_ttl=24h`;
  4. deja `role_id` y `secret_id` en `secretos/vault_role_id` y `secretos/vault_secret_id`
     (ignorados por git);
  5. opcional: copia `demo_token` desde `.env.broker` al gestor, para probar sin escribirlo a mano.
- **`red-aislada`:** perfil `gestor` con el servicio `openbao` y una red `gestor`
  (`internal` + `inhibit_ipv4`) que solo comparten `broker` y `openbao`. `verificar.sh` suma dos
  chequeos cuando el perfil está activo: el agente y `app` no resuelven ni alcanzan a `openbao`.
  Sin el perfil, los chequeos se omiten con un aviso: la capa `imagen` del CI no descarga OpenBao
  (minutos de Actions).

### P-08 — Pruebas con un gestor simulado
`tests/vault_util.py`: un gestor falso en FastAPI, montado con `ASGITransport` (como el broker en
SPEC-0010), con login AppRole, renovación, KV v2, y palancas para las pruebas:
- rotar un valor, borrar una clave, responder `403`/`500`/JSON roto/respuesta enorme;
- caer (el transporte lanza un error de conexión) y volver;
- contar las lecturas, para la lectura única concurrente y la espera de 5 s.

Las pruebas de broker existentes (`modo_broker`) no cambian: siguen con la fuente de entorno.

## Contratos
- **Variables nuevas (solo `broker`):**

  | Variable | Qué es |
  |---|---|
  | `SECRETOS_FUENTE` | `entorno` (por defecto) o `vault` |
  | `SECRETOS_VAULT_CONFIG` | ruta al JSON de P-03 |
  | `AGENTGUARD_VAULT_ROLE_ID` (y `_FILE`) | identidad AppRole del broker |
  | `AGENTGUARD_VAULT_SECRET_ID` (y `_FILE`) | credencial AppRole; sensible |

- **`InformeBroker`** (canal interno): suma `fuente`, opcional.
- **`GET /api/v1/secretos/estado`:** suma `fuente`. No quita campos.
- **API para agentes (REST y MCP) y `SECRETOS_CONFIG`:** sin cambios.

## Riesgos
| Categoría | Riesgo | Mitigación |
|---|---|---|
| Seguridad | Quien compromete el broker obtiene el token del gestor y el `secret_id`. | Política de solo lectura sobre `agentguard/*`, token de 15 min, `secret_id` con vencimiento; se revocan en el gestor. Es la ventana que la spec acepta acotar, no cerrar. |
| Seguridad | Una ruta o un error del gestor filtra información en logs o en `/estado`. | Errores fijos (P-06), `CanalCaido` sin detalles, `repr` sin rutas; prueba que busca valores, token y `secret_id` en todos los logs (como SPEC-0010 T18). |
| Seguridad | Un valor viejo rotado por filtración sigue sirviendo. | D-03: sin valores vencidos; y el viejo queda en el DLP (P-05). |
| Disponibilidad | El gestor cae y las acciones con secreto dejan de andar al vencer la caché. | Es la decisión D-03. `ttl_s` configurable da margen; `/filtrar` y las acciones sin secreto siguen (E9). |
| Rendimiento | Cada vencimiento suma un viaje al gestor en la acción que lo encuentra. | Una lectura por secreto cada `ttl_s`; criterio < 50 ms p50 en local. |
| Técnico | La renovación en segundo plano falla en silencio. | El estado muestra «sin acceso»; las pruebas cubren renovar, no renovable, `403` y login con espera creciente. |
| Mantenibilidad | OpenBao y Vault divergen en el API. | Solo se usan KV v2, AppRole y `renew-self`, que son el API estable y común a los dos. |

## Validación
1. **Unitarias** (`test_spec0011_*`) con el gestor falso:
   - lectura, convención de rutas y `rutas` explícitas; clave ausente; valor corto;
   - caché vigente sin ir al gestor; vencida que relee; rotación usada en ≤ `ttl_s` con el reloj
     falso;
   - valor viejo bloqueado por el DLP y limpiado de la respuesta tras rotar;
   - gestor caído: `503` con caché vencida, `/filtrar` sigue, espera de 5 s entre intentos;
   - concurrencia: 20 acciones a la vez → 1 lectura;
   - login, renovación, no renovable, `403` que fuerza el login, espera creciente hasta 60 s;
   - E1: `AGENTGUARD_SECRETO_*` retirados y avisados con `vault`;
   - E4: ningún log, error, `repr` ni `/estado` trae un valor, el token, el `secret_id` ni rutas;
   - `ClienteInterno`: `http` al gestor rechazado salvo `localhost` o `SECRETOS_HTTP_LOCAL`.
2. **Arquitectura:** `httpx` sigue solo en `salida.py` e `interno.py`; la configuración de entorno
   por defecto no cambia nada (las 986 pruebas existentes en verde).
3. **Frontend:** `secretos.ts` con la fuente y las lecturas, con prueba.
4. **Integración e imagen:** sin cambios (el broker no usa la base; el CI no descarga OpenBao).
5. **Manual (guiada, la corre Alex):** compose con el override y OpenBao, `iniciar.sh`, una acción
   con `demo_token` desde el gestor; rotarlo con `bao kv put` y ver el valor nuevo en ≤ `ttl_s` sin
   reiniciar; parar OpenBao y ver el `503` tras vencer la caché; medir la lectura (< 50 ms p50); la
   red aislada con el perfil `gestor` y `verificar.sh`.
