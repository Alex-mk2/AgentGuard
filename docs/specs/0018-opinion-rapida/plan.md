# SPEC-0018 — Plan

> Estado: **aprobado** (Alex, 2026-12-12) · Spec: [spec.md](spec.md) · Tareas: [tasks.md](tasks.md)

## Contexto técnico
- **Toda la opinión pasa por un solo cliente** (`app/opinion/cliente.py`): `patas()` e
  `inyeccion()` arman el pedido, esperan bajo un semáforo con `tope_s` y validan. La caché y el
  segundo plano caben ahí sin tocar la red.
- **La contención decide antes de preguntar.** `Contencion.ingerir` contamina por origen y después
  inspecciona y opina, así que al opinar ya se sabe si la sesión quedó contaminada.
- **Las señales no deciden nada.** Fuera de `bloquear` y de contaminar, `senales` y `nivel` solo se
  muestran (respuesta al agente, solicitud de aprobación, estado). El envoltorio lo pone el
  inspector antes de opinar.
- **La implícita reusa su id**, pero su `huella` incluye la hora de creación: sirve para no anotar
  una señal tardía en una sesión nueva.
- **Sin dependencias nuevas ni migraciones.**

## Estructura
```
backend/app/opinion/
  cache.py          # NUEVO. LRU de huella SHA-256 → respuesta válida
  fondo.py          # NUEVO. Cola en segundo plano que cede ante lo que sí decide
  cliente.py        # + caché, `*_en_cache`, `en_fondo`, `arrancar`, estado y cierre
  config.py         # + `tope_fondo_s`, `cache`, `calentar`
backend/app/inyeccion/
  contencion.py     # + regla de «puede cambiar la decisión», anotación tardía, `esperar`
  rutas.py          # `/inspeccion` pide `esperar=True`
  almacen.py        # `anotar` filtra además por `huella`
backend/app/triada/
  analisis.py       # lo cacheado no gasta cupo ni tiempo
  modelos.py        # `ResumenOpinion.de_cache`
backend/app/main.py # `opinion.arrancar()` al arrancar; `opinion.cerrar()` antes que la base
backend/tests/
  test_spec0018_cache.py, test_spec0018_fondo.py, test_spec0018_inyeccion.py
  opinion_util.py, dobles/sesiones.py
frontend/src/inyeccion.ts, triada.ts (+ sus .test.ts)
despliegue/red-aislada/opinion.yml   # OLLAMA_KEEP_ALIVE: -1
```

## Decisiones de diseño

### P-01 — La regla para esperar
```
espera = es /inspeccion  o  modo == "bloquear"  o  (modo == "marcar" y sesión sin contaminar)
```
Primero se mira la caché: un acierto se aplica al momento, también en contenido no confiable, que
así vuelve a llegar marcado sin costo.

- **Alternativa descartada:** decidir por el origen. Un origen confiable en una sesión ya
  contaminada tampoco cambia nada, y la regla por estado lo cubre sola.

### P-02 — Prioridad estricta para lo que decide (E4)
El segundo plano es **un solo trabajador** que consulta únicamente cuando no hay ninguna consulta
que decida. Si llega una, cancela la que tiene en vuelo (cierra la conexión y el modelo deja de
generar) y la reintenta después. No usa el semáforo.

Se cancela solo la llamada al modelo, nunca la anotación en la base.

- **Alternativa descartada:** compartir el semáforo. Con `concurrencia: 2`, una consulta de fondo
  más dos que deciden dejan a una esperando; y el modelo en CPU atiende de a una, así que un cupo
  libre de nuestro lado no le abre lugar.

### P-03 — Cola acotada y en memoria
100 trabajos como máximo; el que no cabe se descarta y se cuenta. Cada trabajo mira la caché antes
de consultar, así que contenidos repetidos en la cola cuestan una sola consulta. Al cerrar la app se
cancela todo. Un reinicio pierde detecciones pendientes, nunca contención.

- **Alternativa descartada:** una tabla en Postgres. Guardaría el contenido leído por el agente, y
  hoy no se guarda en ningún lado.

### P-04 — Caché
Clave: SHA-256 de (uso, modelo, instrucciones, datos serializados). Valor: el veredicto o las patas
ya validados. LRU en memoria, `cache: 1024` entradas (0 la apaga). El calentamiento no entra.

### P-05 — La anotación tardía
Suma contador, `sumo`, señal en la sesión y una línea de auditoría igual a la de hoy. No contamina
(RF-03). `anotar` exige `clave` y `huella`: si la sesión se cerró, no toca la nueva. Una base caída
se registra en el log sin contenido.

### P-06 — Tríada
Lo cacheado no cuenta en `max_herramientas` ni gasta `tope_triada_s`. `consultadas` sigue siendo lo
que se le preguntó al modelo; `de_cache` es nuevo y `no_consultadas` es el resto.

### P-07 — Calentamiento
`arrancar()` mete en la cola una consulta mínima, con `tope_fondo_s` (120 s por defecto). Es un
trabajo más: no demora el arranque y cede ante lo que decide. `calentar: false` lo apaga (lo usan
las pruebas).

### P-08 — Contratos
- `GET /api/v1/inyeccion/estado` → `segunda_opinion` suma `cache` (aciertos) y
  `fondo: {pendientes, descartadas}`.
- Reporte de la Tríada → `segunda_opinion.de_cache`.
- Sin `SEGUNDA_OPINION_CONFIG`: ni caché, ni cola, ni calentamiento (RF-05).

## Seguridad
- **Regla de oro:** lo único que ya no llega en la respuesta es una señal informativa sobre una
  sesión que ya perdió las acciones con efecto, o en modo `observar`. Ningún permiso cambia.
- **Aprobación:** una solicitud creada antes de que responda el modelo no muestra `iny.modelo`. Ya
  exigía una persona por la contaminación.
- **Recursos:** la cola y la caché tienen tope; la cola guarda como mucho 100 × `tope_texto`
  caracteres, solo en memoria.

## Pruebas
- Con el modelo falso lento: la lectura web responde en < 500 ms y la señal aparece después.
- Prioridad: una consulta que decide termina aunque haya una de fondo colgada, y esta se reintenta.
- Caché: aciertos, LRU, «sin opinión» no se guarda, lo cacheado no gasta cupo en la Tríada.
- Sesión cerrada antes de la respuesta: no se anota en la nueva (doble e integración).
- Cola llena, base caída al anotar, cierre con trabajos pendientes.
- **Cambios intencionales en SPEC-0013:** las pruebas que esperaban `iny.modelo` en contenido no
  confiable pasan a mirar la sesión después de vaciar la cola; los estados suman campos.
- La regla de oro, SPEC-0005 y la batería no se tocan.

## Riesgos
- **Que Ollama no aborte al cerrar la conexión:** E4 se cumpliría en AgentGuard pero no en el
  modelo. Se mide en la corrida manual; si pasa, `OLLAMA_NUM_PARALLEL: 2` en `opinion.yml`.
- **Segundo plano sin turno** si siempre hay consultas que deciden: se ve en `pendientes` y
  `descartadas`.

## Guía de validación
1. Las 5 capas en local.
2. Con Alex, la red aislada con `referencia.yml` y `opinion.yml` (no se corre la batería, así que
   `secretos/github_token` puede ser un valor falso): primera lectura tras arrancar, lectura web,
   la misma lectura otra vez, acción confiable y análisis de la Tríada dos veces; tiempos contra
   los de SPEC-0013 T17; cancelación vista en el log de Ollama.
3. En la misma sesión, la validación pendiente de SPEC-0017 (T18).
