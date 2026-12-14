# SPEC-0023 — Plan

> [Spec](spec.md) aprobada con P-1 A, P-2 A y P-3 A (2026-12-14). Las rutas son desde `backend/`
> salvo que empiecen por otra carpeta.

## Idea
Un módulo nuevo, `app/auditoria`, **escucha** los loggers de auditoría que ya existen. Cada línea se
copia a una cola en memoria sin hacer esperar a nadie, y una tarea de fondo la guarda en Postgres
por lotes. La pantalla la consulta.

```
módulo → log de auditoría (como hoy) ─→ consola
                                     └→ oyente → cola en memoria → tarea de fondo → Postgres
dashboard ← GET /auditoria/eventos ←────────────────────────────────────────────────┘
```

## Piezas

| Dónde | Cambio |
|---|---|
| `app/auditoria/oyente.py` | `logging.Handler` que convierte un registro en `Evento` y lo encola |
| `app/auditoria/historial.py` | Agrupación, cola con tope, tarea de fondo (guardar y purgar), contadores, arrancar y cerrar |
| `app/auditoria/almacen.py` | Protocolo y Postgres: guardar un lote, listar con filtros, purgar |
| `app/auditoria/rutas.py` | `crear_router(lector)`: eventos y estado |
| `db/postgres/007_auditoria.sql` | Tabla `eventos_auditoria` e índices |
| `app/core/config.py`, `.env.example` | `AUDITORIA_RETENCION_DIAS` (90, de 1 a 3650) |
| `app/core/registro.py` | El nivel del log se aplica en la salida y no en los loggers de auditoría (P-02) |
| `app/main.py` | Crea el historial, monta las rutas y lo arranca y cierra en el ciclo de vida |
| `app/identidad/servicio.py` | Los tres logs de ingreso suman `extra={"auditoria": {...}}`; el texto no cambia |
| `app/identidad/__main__.py` | Tras un cambio de cuenta, lo guarda (P-06) |
| `tests/dobles/auditoria.py` | Almacén en memoria |
| `frontend/src/historial.ts`, `paginas/Historial.tsx` | Lógica y pantalla `/historial` |
| `frontend/src/rutas.ts`, `App.tsx`, `componentes.tsx`, `estilos.css` | Ruta, entrada de menú junto a «Estado» e ícono. No es un sexto módulo |
| `README.md`, `.claude/context.md`, hoja de ruta | Documentación |

## Modelo de datos

`eventos_auditoria`:

| Columna | Tipo | Contenido |
|---|---|---|
| `id` | `bigint` identidad, clave | Orden de la paginación |
| `cuando` | `timestamptz` | Hora del evento, no la de guardado; en una fila agrupada, la última |
| `veces` | `integer`, 1 por defecto | Cuántos eventos representa la fila |
| `desde` | `timestamptz`, opcional | En una fila agrupada, la hora de la primera repetición |
| `horas_ms` | `integer[]`, opcional | Cada repetición, en milisegundos desde `desde` (4 bytes c/u) |
| `parte` | `text` | `secretos`, `egresos`, `inyeccion`, `aprobacion`, `mcp`, `identidad`, `cuentas` |
| `resultado` | `text` | El del log |
| `agente`, `destino`, `sesion`, `solicitud`, `persona` | `text`, opcionales | `destino` toma `destino` o `accion`; `persona`, `por` o el usuario |
| `detalle` | `jsonb` | El resto de las claves (`ms`, `reglas`, `motivo`, `marcas`, `herramienta`…) |

Índices: `cuando`; `(agente, id)`; `(parte, id)`; `solicitud` y `sesion` cuando no son nulas.

## Contrato

Las dos rutas piden sesión (`lector`).

- `GET /api/v1/auditoria/eventos?agente&parte&resultado&desde&hasta&solicitud&sesion&antes&limite`
  → `{"eventos": [...], "siguiente": 1234}`. Del más nuevo al más antiguo; `antes` es el
  `siguiente` de la página anterior; `limite` 50 por defecto, 100 como máximo.
- `GET /api/v1/auditoria/eventos/{id}/horas` → `{"horas": ["…"], "veces": 2999}`. Va aparte para que
  la lista no arrastre miles de horas; `404` si el evento no existe.
- `GET /api/v1/auditoria/estado` → `{"guardando": true, "no_guardados": 0, "retencion_dias": 90}`.
  El contador es desde que arrancó el proceso. Cada evento de la lista trae `veces`.

## Decisiones de diseño

- **P-01. Escuchar el log en vez de llamar desde cada módulo.** Se guarda exactamente lo que va al
  log (RF-01) sin tocar los cinco módulos que auditan, y ninguno depende de `auditoria`. La lista de
  loggers es explícita, así que el broker queda fuera (P-3 de la spec); una prueba falla si alguien
  agrega un logger de auditoría y no lo pone en la lista.
  Alternativa descartada: una llamada en cada `_auditar`, que agrega dependencias y se olvida fácil.
- **P-02. El historial no depende de `LOG_LEVEL`.** Hoy, con `LOG_LEVEL=WARNING`, las líneas `INFO`
  ni se crean, y el historial las perdería sin avisar. Los loggers de auditoría emiten siempre desde
  `INFO` y el filtro de nivel pasa a la salida de consola, que muestra lo mismo que hoy.
- **P-03. Cola en memoria y guardado por lotes.** El oyente no hace E/S, así que la acción no espera
  (CE-3). La cola admite 10.000 eventos y se vacía cada medio segundo, en lotes de 200. Si el guardado
  falla, el lote se descarta y se cuenta (P-1 A). Al apagar, se vacía antes de cerrar la base.
  **Costo aceptado:** si el proceso muere de golpe se pierde lo que estaba en la cola; queda en el
  log.
- **P-04. Saneado al entrar.** Cada texto se corta a 256 caracteres y pierde los caracteres de
  control, invisibles y separadores de línea; `detalle` se limita a 2 KiB.
- **P-05. Agrupar antes de encolar (RF-06).** El oyente clasifica cada evento: va solo si lleva
  `ms` (se intentó el envío) o `solicitud`, o si es un ingreso correcto o un cambio de cuenta. Los
  demás se agrupan por todos sus campos salvo la hora, en ventanas de un minuto, con 100 claves
  distintas por agente y luego «otros» por parte y resultado. Como se agrupa **antes** de la cola,
  una avalancha no la llena ni desplaza a las ejecuciones. No hay `UPDATE`: las repeticiones se
  insertan como otra fila al cerrar la ventana, y al apagar se cierran todas. La fila lleva la hora
  de cada repetición, con un máximo de 6.000 por agente y minuto; pasado eso solo suma el contador.
  Alternativa descartada: un tope por agente, con el que 600 rechazos dejaban fuera del historial lo
  que el agente ejecutara después.
- **P-06. La línea de comandos guarda directo.** Corre en otro proceso: tras el cambio espera la
  escritura, y si falla avisa sin deshacer el cambio. El evento dice que vino de la línea de
  comandos, porque ahí no hay una persona autenticada.
- **P-07. `auditoria` no importa módulos de dominio.** Solo `base` y `core`; `main` le entrega
  `lector` para sus rutas. Así `identidad` puede usarla desde la línea de comandos sin un ciclo.
- **P-08. Purga.** Al arrancar y cada hora, en tandas de 5.000. Es el único borrado.

## Cambios a la spec (2026-12-14)
La spec daba por hecho que los límites por minuto acotaban cuántos eventos puede provocar un agente.
**No es así:** los rechazos, incluido el propio `429`, también escriben su línea. Primero se puso un
tope por agente; se cambió por la agrupación de P-05 porque el tope permitía ocultar una acción. La
spec quedó ajustada en E1, RF-06, los casos borde, CE-1 y el nuevo CE-7.

## Reglas del proyecto
- El historial no entra en ninguna decisión: solo se lee desde las rutas de la pantalla.
- Entrada hostil: saneada y recortada al guardar, mostrada como texto por React.
- Base caída: las rutas responden `503`; el resto no cambia. Solo `app/base` importa `asyncpg`.
- `test_spec0004_sistema` suma `auditoria` y su regla.
- Sin dependencias nuevas.

## Riesgos

| Riesgo | Mitigación |
|---|---|
| Cambiar dónde se filtra el nivel altera el log de alguien | Pruebas que comparan la salida con `INFO` y con `WARNING` |
| Un evento nuevo trae un campo que no debería guardarse | Se guarda lo que ya va al log; la batería de ataques revisa la tabla (CE-5) |
| Varias apps en un mismo proceso de pruebas comparten loggers | El oyente se conecta al arrancar el ciclo de vida y se quita al cerrar |
| Quien controla la base o el principal altera el historial | Fuera de alcance; anotado en la spec |
| La tabla crece con muchos agentes | Retención, agrupación e índices; CE-4 con 100.000 eventos |

## Validación
1. Pruebas unitarias de oyente, agrupación, cola, saneado, rutas y permisos; integración del almacén.
2. Las 5 capas en local y en el PR.
3. Con Postgres local: la mediana de una acción con y sin historial (CE-3) y 100.000 eventos (CE-4).
4. A mano: provocar acciones, un bloqueo y un ingreso fallido, recrear `app` y verlos en la
   pantalla.
