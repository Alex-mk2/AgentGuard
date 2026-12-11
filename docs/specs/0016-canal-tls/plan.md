# SPEC-0016 — Plan

> Estado: **aprobado** (2026-12-10) · Autor: Alex · Fecha: 2026-12-10 · [Spec](spec.md)

## Contexto técnico
- La imagen trae Python 3.13.5, OpenSSL 3.5, uvicorn 0.55, uvloop, httpx 0.29 y `cryptography`.
  **No se agregan dependencias.**
- `app` habla con el broker por `ClienteInterno` (`egresos/interno.py`). El broker se sirve con un
  solo `uvicorn.Server` y dos sockets (canal 8001 y página 8002), repartidos por `Despacho`.
- Dos límites de uvicorn y de Docker condicionan el diseño:
  - un `uvicorn.Server` aplica **el mismo TLS a todos sus sockets**;
  - un archivo montado suelto (así son los *secrets* de compose) no ve un reemplazo por
    renombrado: solo una escritura sobre el mismo archivo.

**Comprobado antes de escribir este plan**, en la imagen y con uvloop (script de prueba, no
versionado): un `SSLContext` que delega `wrap_bio` en el contexto vigente permite cambiar
certificado, clave y CA sin reiniciar; y un `sslobject_class` propio corta en el handshake un par
sin el uso exigido, sin que se lea la petición. Cliente sin certificado, de otra CA, sin uso
extendido o con el uso equivocado: rechazado. Nombre que no calza: rechazado.

## Estructura
```
backend/app/pki/              # paquete nuevo, no importa ningún módulo
  __init__.py                 # lo público
  __main__.py                 # python -m app.pki emitir …
  emitir.py                   # CA y certificados (E4)
  contexto.py                 # contextos TLS rotativos y uso extendido (E1, E2, E7)
  estado.py                   # vencimientos y avisos (E8)
backend/app/egresos/interno.py    # acepta un SSLContext; regla de URL del broker (E9)
backend/app/secretos/remoto.py    # arma el contexto de `app`; motivo del fallo del canal
backend/app/secretos/canal.py     # InformeBroker.canal
backend/app/secretos/broker.py    # estado y avisos (E8, E10)
backend/app/core/config.py        # SECRETOS_BROKER_CA, _CERT, _CLAVE
backend/app/broker/__main__.py    # arma los escuchas con su TLS
backend/app/broker/servicio.py    # configuración TLS, app de salud, estado del canal
backend/app/broker/despacho.py    # tercer puerto (salud)
backend/app/arranque.py           # un servidor por escucha, con su TLS
Dockerfile                        # healthcheck
frontend/src/secretos.ts, paginas/Secretos.tsx   # ficha del canal
despliegue/red-aislada/           # compose, preparar.sh, verificar.sh
docker-compose.override.ejemplo.yml, .env.example, .env.broker.example, README, context.md
```

## Decisiones del plan

### P-01. Paquete `app/pki`
Emitir certificados, comprobar el uso extendido y leer vencimientos necesitan `cryptography`, que
hoy solo importa `app/firma`. Se crea `app/pki`, sin dependencias de otros módulos, y la prueba de
arquitectura pasa a permitir `{firma, pki}`. Dependencias nuevas: `secretos → pki` y `broker → pki`.
`egresos` recibe el `SSLContext` ya armado y no importa `pki`.

*Descartado:* meterlo en `app/firma` (mezcla aprobaciones con transporte) o invocar `openssl` (la
imagen no tiene shell).

### P-02. Rotación: se reemplaza el contexto entero
`contexto.py` entrega un `SSLContext` fijo cuyo `wrap_bio` delega en el contexto vigente. Cada
conexión nueva pasa por ahí; antes, como mucho cada 30 s, compara el contenido de los archivos. Si
cambió, arma **un contexto nuevo completo** y solo lo asigna si carga bien y no está vencido. Si no,
queda el anterior y el motivo va al log y a `/estado` (E7). Sin tareas de fondo. Sirve igual para
`app` (cliente), el canal y la página.

*Descartado:* `load_cert_chain` sobre el contexto en uso (una clave que no calza puede dejarlo a
medias); `sni_callback` (no cambia con seguridad la CA de confianza); reiniciar (pierde anuncios y
firmas).

### P-03. Uso extendido exigido de forma explícita
OpenSSL acepta un certificado **sin** la extensión de uso extendido. Los contextos del canal usan un
`sslobject_class` que, al terminar el handshake, exige `clientAuth` (en el broker) o `serverAuth`
(en `app`) y corta si falta. Además: TLS 1.2 mínimo, `check_hostname` en el cliente,
`CERT_REQUIRED` en el servidor, solo la CA configurada (nunca las del sistema) y
`VERIFY_X509_STRICT`. Un certificado externo (E5) debe cumplir RFC 5280.

### P-04. Un `uvicorn.Server` por escucha
`arranque.servir` recibe una lista de escuchas `(host, puerto, contexto o nada)` y levanta un
servidor por cada una en el mismo ciclo de eventos, con **la misma instancia** de la app. Así
comparten los anuncios en memoria. Solo el primero corre el ciclo de vida y captura las señales; al
recibirlas detiene a los demás. El proceso principal sigue con un único servidor.

### P-05. Healthcheck por un puerto solo local
Con TLS mutuo en el canal, el healthcheck no tiene certificado de cliente. El broker abre entonces
un tercer escucha en **`127.0.0.1`** (`SALUD_PUERTO`, 8003 por defecto), en claro, que solo
responde `/api/v1/health`. El `HEALTHCHECK` usa ese puerto si ve `BROKER_TLS_CERT`. Fuera del
contenedor no se alcanza. Sin TLS, todo sigue como hoy.

### P-06. Configuración: completa o nada
| Proceso | Variables (rutas a archivos PEM) |
|---|---|
| `app` | `SECRETOS_BROKER_CA`, `SECRETOS_BROKER_CERT`, `SECRETOS_BROKER_CLAVE` |
| broker, canal | `BROKER_TLS_CERT`, `BROKER_TLS_CLAVE`, `BROKER_TLS_CA_CLIENTES` |
| broker, página | `FIRMA_TLS_CERT`, `FIRMA_TLS_CLAVE` (opcional, D-03) |

- `https` en la URL exige las tres de `app`. **Cambia el comportamiento:** hoy `https` sin ellas
  verifica contra las CA del sistema; pasa a ser inválido (RF-02).
- `http` en la URL con alguna de las tres definida también es inválido: probablemente un error, y
  falla cerrado.
- En `app`, inválido → arranca, las acciones dan `503` y el motivo va a `/estado`. En el broker,
  inválido → no arranca y nombra la variable, nunca la ruta.
- Página con TLS y `origenes_pagina` en `http://` → aviso en `/estado` (las firmas fallarían).

### P-07. Qué URL en claro se acepta (E9)
`http` vale hacia `localhost`, una IP de loopback o una etiqueta DNS sin puntos que **empiece con
una letra**. Así no pasan como «nombre sin puntos» una IPv6 (`fd00::1`) ni una IP escrita como
número (`2130706433`). La regla es solo del broker; Vault y el modelo local no cambian.

### P-08. El comando
```
python -m app.pki emitir --salida DIR --nombre broker [--nombre …] [--dias 90]
                         [--solo servidor|cliente]
```
```
DIR/ca/     ca.pem, ca.key          # nunca se monta (E3)
DIR/broker/ ca.pem, cert.pem, clave.pem
DIR/app/    ca.pem, cert.pem, clave.pem
```
- Crea la CA solo si no existe; renovar reutiliza la que hay. Nunca la reemplaza solo.
- Un archivo nuevo se crea `0600`. Uno existente se **sobrescribe en el mismo archivo**, sin cambiar
  sus permisos: así la rotación se ve a través de un *secret* de compose (E6 y E7 a la vez). Leer
  a medio escribir falla la validación y se reintenta (P-02).
- Un certificado externo que se rote por renombrado (certbot, un agente de Vault) debe montarse
  como **directorio**; queda en el README.
- Corre desde la imagen: `docker run --rm -v "…:/salida" agentguard python -m app.pki emitir …`.

### P-09. Dónde va TLS en los despliegues
- `despliegue/red-aislada/`: TLS mutuo **por defecto**. `preparar.sh` emite los certificados en
  `secretos/tls/` (ya ignorado), con claves `644` dentro de un directorio `700`, como los demás
  secretos de ese despliegue: el usuario 65532 del contenedor tiene que leerlas.
- `docker-compose.override.ejemplo.yml`: TLS mutuo, con el comando para emitir.
- `docker-compose.yml` (el `up` rápido de desarrollo): **sigue en claro**, con el aviso permanente
  de E10. Exigir certificados ahí rompería la puesta en marcha en un paso.

## Modelo de datos
No hay cambios en la base.

## Contratos
**`InformeBroker.canal`** (opcional, como `fuente` y `aprobacion`):
```json
{"modo": "tls_mutuo", "broker_vence": "2027-03-10T00:00:00Z",
 "ca_vence": "2031-12-10T00:00:00Z", "error": null}
```
**`GET /api/v1/secretos/estado`** suma `canal`: lo del broker más `app_vence` y el estado propio de
`app`. Si el handshake falla, `app` informa lo suyo y un error genérico de certificado, sin
detalles. Los avisos (en claro; vence en 14 días o menos; vencido) van en `avisos`. Nunca rutas,
claves ni números de serie.

`CanalCaido` distingue un fallo de certificado de uno de conexión, sin más datos. Para el agente
los dos siguen siendo el mismo `503`.

## Riesgos
| Riesgo | Mitigación |
|---|---|
| `wrap_bio` y `sslobject_class` son puntos de extensión poco usados; un Python o uvloop nuevo podría saltárselos y dejar un canal sin la comprobación | Pruebas con un servidor TLS real en la suite y en `verificar.sh`; si cambian, falla el CI |
| P-04 toca el arranque que comparten `app` y el broker | El principal conserva su camino de un solo servidor; prueba de apagado con `SIGTERM` |
| Certificados que vencen sin que nadie mire | Aviso a 14 días en el dashboard (E8). No hay renovación automática |
| Robo de `ca.key` | No se monta en ningún contenedor; queda en el README que se guarde fuera del despliegue |
| Reloj desfasado | Rechazo y motivo en `/estado` |

## Guía de validación
1. **Unitarias** (`test_spec0016_*`): emisión (usos, vigencias, permisos, nombres inválidos sin
   reflejarlos); contextos contra un servidor real en `127.0.0.1` (cada rechazo de E1, E2 y casos
   borde, sin que se lea la petición); rotación válida, inválida y vencida; configuración a medias;
   reglas de URL; `/estado` sin rutas ni claves; arquitectura.
2. **Flujo completo** con el broker servido de verdad por TLS: una acción, un anuncio y una firma;
   rotar y comprobar que siguen (CE-3).
3. **Frontend:** `secretos.test.ts` y build.
4. **Red aislada** (`verificar.sh`): el canal no responde a `http://`; sin certificado de cliente no
   hay respuesta (CE-2); `app` sí llega; `ca.key` no está en ningún contenedor; rotar el
   certificado del broker se ve en 60 s o menos; el healthcheck pasa.
5. **Latencia** (CE-4): p50 de una acción con y sin TLS, menos de 5 ms de diferencia.
6. **Las 5 capas** en verde.

## Excepciones a las reglas del proyecto
- `cryptography` deja de ser exclusivo de `app/firma`: lo importan `firma` y `pki` (P-01).
- Cambio intencional en pruebas existentes: `broker_util.py` y `test_spec0015_broker.py` usan
  `http://broker.prueba:8001`, que con E9 deja de ser válida; pasan a un nombre sin puntos.
