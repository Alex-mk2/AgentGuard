# SPEC-0017 — Plan

> Estado: **aprobado** (2026-12-11) · Autor: Alex · Fecha: 2026-12-11 · [Spec](spec.md)

## Contexto técnico
- `app/inyeccion/sesiones.py` guarda dos diccionarios en memoria y es síncrono. `Contencion` lo usa
  el broker, el egreso web, la ruta de inspección y el servidor MCP, que además tiene su propio
  diccionario `Mcp-Session-Id` → versión.
- La aprobación ata cada boleto a `huella_sesion = SHA-256(id, hora de creación)` y se entera de las
  sesiones retiradas por un callback (`Contencion.al_cerrar`).
- Los módulos consultan Postgres con `ConexionPostgres`, que ya traduce una base caída a
  `ServicioNoDisponible` (`503`). `DATABASE_URL` es obligatoria.

## Estructura
```
backend/
  app/inyeccion/
    almacen.py        # NUEVO: `AlmacenSesionesPostgres` (el protocolo `AlmacenSesiones` vive en sesiones.py)
    sesiones.py       # async; sin diccionarios: todo pasa por el almacén
    contencion.py     # métodos async; protocolo MCP al abrir
    rutas.py          # `await`
  app/mcp/            # sin diccionario propio de sesiones
  app/secretos/       # `await` y el error de D-02
  app/egresos/web.py  # ídem
  app/aprobacion/huella.py   # `huella_sesion` lee `sesion.huella`
  app/main.py         # conecta el almacén
  db/postgres/005_sesiones_contencion.sql
  tests/dobles/sesiones.py   # NUEVO: el almacén en memoria, solo para pruebas
frontend/src/          # botón para cerrar la sesión implícita (E9)
despliegue/red-aislada/verificar.sh   # contaminar, reiniciar `app` y comprobar
```

## Decisiones del plan

### P-01. La base es la única copia
No hay caché: cada petición lee su sesión al resolverla, y toda marca se escribe antes de responder.
Así RF-03 se cumple sin invalidaciones. Basta leer al resolver: cualquier petición que el agente
haga **después** de recibir un contenido llega después de que su marca quedó guardada.
*Descartado:* caché con escritura directa. Ahorra una consulta y trae el riesgo que la spec cierra.

### P-02. El almacén en memoria solo existe en las pruebas
Sin almacén, la contención lanza `ServicioNoDisponible` (RF-04), como la puerta de aprobación sin el
suyo. El doble vive en `tests/dobles/` y `crear_app` recibe `sesiones=`.
*Costo:* hay que pasarlo en las pruebas que hoy crean la app o la contención sin nada.
*Descartado:* dejar la memoria como valor por defecto; un descuido en `main` reabriría el hueco.

### P-03. La tabla guarda huellas, nunca ids
La clave es `SHA-256(id)`. Se guarda aparte la huella de aprobación (`id` y hora de creación), para
poder cancelar las solicitudes de una sesión que venció sin tener su id. Pasa a ser un campo de
`Sesion`. Con la hora de creación guardada, los boletos y solicitudes pendientes **sobreviven al
reinicio**, también los de la sesión implícita.

### P-04. Vencimiento con hora de reloj
`ultima` es `timestamptz` y el TTL se compara contra el reloj de `app` (inyectable en las pruebas),
en vez del reloj monotónico, que empieza de cero. Las vencidas se borran al resolverlas y, además,
con un barrido que corre como mucho una vez por minuto cuando hay actividad. Sin tareas de fondo.
Cambiar el TTL aplica a lo guardado.

### P-05. Escrituras atómicas
- La contaminación es un `UPDATE … WHERE contaminada_desde IS NULL`: vale la primera.
- La implícita se crea con `INSERT … ON CONFLICT`; si al contaminarla ya no está (la cerraron
  durante la petición), se vuelve a crear **contaminada**.
- Los topes (100 por agente, 10.000 en total) se cuentan en la base, con un candado en el proceso
  para que dos aperturas a la vez no los pasen.

### P-06. El error de D-02 es `424`
Si la acción salió y la marca no se pudo guardar, el broker y el egreso web responden `424` con «La
acción se envió, pero no se pudo registrar la sesión: no se entrega la respuesta. Revisa su efecto
antes de repetirla». Por MCP es un resultado de error con el mismo texto. `424` porque los clientes
no lo reintentan solos, como sí hacen con `502` y `503`. Si la sesión ya estaba contaminada y no hay
nada que guardar, la respuesta se entrega. La inspección, que no envía nada, responde `503`.

### P-07. El servidor MCP usa la misma tabla
La versión de protocolo negociada va en `version_mcp`. Una sesión es MCP si la tiene: sin ella,
`Mcp-Session-Id` recibe `404`, como hoy un id que no abrió `initialize`.

### P-08. Dependencias
`inyeccion → {agentes, base, core, opinion}`. Sigue sin importar `aprobacion` ni `asyncpg`; se
actualiza `test_spec0004_dependencias_en_un_sentido` (cambio intencional de SPEC-0005 RF-03).

## Modelo de datos
`005_sesiones_contencion.sql`:

| Columna | Tipo | Nota |
|---|---|---|
| `clave` | `bytea` PK | SHA-256 del id |
| `huella` | `bytea` | la de las aprobaciones (P-03) |
| `agente` | `text` | |
| `implicita` | `boolean` | |
| `corta` | `text` | para mostrar y auditar |
| `acciones`, `hosts` | `text[]` | `NULL`: todas las del agente |
| `origen`, `contaminada_desde` | `text`, `timestamptz` | `NULL`: limpia |
| `senales` | `jsonb` | regla → conteo; nunca contenido |
| `version_mcp` | `text` | `NULL`: no es MCP |
| `creada`, `ultima` | `timestamptz` | |

Índices por `ultima` y por `agente`.

## Contratos
- La API y las cabeceras no cambian (RF-07). Códigos nuevos posibles: `503` donde la base está caída
  y `424` (P-06) en el broker y el egreso web.
- `crear_app(..., sesiones: AlmacenSesiones | None = None)`.
- `Contencion.sesion`, `abrir`, `cerrar` y `estado` pasan a ser `async`; `autorizar_*` sigue igual.

## Riesgos
| Riesgo | Mitigación |
|---|---|
| Cambio ancho: sync → async en cuatro módulos y en muchas pruebas | mypy estricto marca cada `await` que falte; tareas en orden para que la suite corra entre una y otra |
| Un `await` olvidado deja pasar una acción | mypy y una prueba por tipo de sesión de punta a punta |
| Más latencia por acción | una consulta al resolver y como mucho una al contaminar; se mide (CE-3) |
| La base pasa a ser necesaria para todo | decidido en D-01; se documenta en el README |
| Una sesión implícita contaminada ya no se limpia reiniciando | es el objetivo; se agrega el botón para que un aprobador la cierre en `/modulos/inyeccion` (E9) |

## Guía de validación
1. Las 5 capas en local.
2. Pruebas de integración contra Postgres: guardar, releer, vencer y topes; la huella de aprobación
   es idéntica tras releer.
3. `verificar.sh`: contaminar la implícita, reiniciar `app` y comprobar que la acción con efecto
   sigue pidiendo aprobación; apagar Postgres y comprobar que nada sale.
4. Latencia p50 en la red aislada antes y después (CE-3).
5. **Con Alex:** contaminar una sesión, reiniciar el stack local, verla en `/modulos/inyeccion` y
   cerrarla desde ahí.

## Excepciones a las reglas del proyecto
Ninguna. Se actualizan `context.md`, el README, y SPEC-0005 RF-04 y SPEC-0007 RF-05 con una nota que
remite aquí.
