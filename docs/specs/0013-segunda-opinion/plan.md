# SPEC-0013 — Plan

> Estado: **aprobado** (Alex, 2026-12-03) · Spec: [spec.md](spec.md) · Tareas: [tasks.md](tasks.md)

## Contexto técnico
- **La Tríada es pura y síncrona.** `analizar(cuerpo)` normaliza, clasifica y arma el `Reporte`
  sin red (`app/triada/analisis.py`); la ruta lo llama en el bucle. Las herramientas
  `sin_clasificar` no suman patas a la severidad principal y fuerzan el peor caso (E12).
- **La inspección es pura y síncrona; la contención es async.** `Inspector.inspeccionar` corre las
  reglas de `REGLAS`/`FUNCIONES` y devuelve un `Resultado` congelado. `Contencion.ingerir` (async)
  contamina por origen **antes** de inspeccionar, salvo orígenes confiables, suma las señales a la
  sesión y a los contadores, y lanza `Contenida(403)` si hay reglas en `bloquear`. Hoy, contenido de
  un origen confiable con señales **no contamina**: es el hueco que cubre E7.
- **La red sale solo por `salida.py` e `interno.py`.** `Salida` solo admite IP públicas (no sirve
  para un modelo local). `ClienteInterno` es un canal fijo, sin proxies ni redirecciones, con tope de
  bytes y errores sin la URL: es justo lo que hace falta para el modelo.
- **Dependencias:** `egresos → inyeccion`. Si `inyeccion` importara `egresos` para usar
  `ClienteInterno`, habría un ciclo. El cliente del modelo no puede vivir en `egresos` ni importarlo.
- **Ollama en la red aislada ya existe** (`referencia.yml`, servicio `modelo`, red interna
  `modelo` que solo comparte con el agente). Habla `/v1/chat/completions` con
  `response_format: {"type": "json_object"}`.
- **Sin dependencias nuevas.**

## Estructura
```
backend/app/opinion/              # NUEVO. Módulo de la segunda opinión; no importa ningún módulo
  __init__.py                     # lo público: SegundaOpinion, crear_segunda_opinion, Canal, esquemas
  config.py                       # ConfiguracionOpinion + cargar; validación de URL local (E14)
  instrucciones.py                # los prompts, como datos (RF-04)
  cliente.py                      # SegundaOpinion: pedir, validar, topes, semáforo, contadores
backend/app/triada/
  analisis.py                     # + analizar_con_opinion (async); severidad con patas del modelo
  modelos.py                      # Origen + "modelo"; Reporte.segunda_opinion (omitido si None)
  rutas.py                        # usa la opinión de app.state si está activa
backend/app/inyeccion/
  reglas.py                       # + "iny.modelo" en REGLAS, con función que nunca calza
  contencion.py                   # + paso de opinión en ingerir; estado con segunda_opinion
backend/app/core/config.py        # + segunda_opinion_config: Path | None
backend/app/main.py               # arma el canal (ClienteInterno) y la SegundaOpinion; la pasa
agente/bateria/casos/A11.json A12.json, contenido/A11.md A12.md
backend/tests/
  opinion_util.py                 # ModeloFalso: un Canal en memoria con guion y fallas
  test_spec0013_opinion.py        # config, URL local, esquema, cada falla de E10, topes
  test_spec0013_triada.py         # E1–E5, D-03, RF-05
  test_spec0013_inyeccion.py      # E6–E9, modos, E7, bloquear
  test_spec0013_regla_de_oro.py   # criterio de éxito: SPEC-0002, SPEC-0005 y batería sin cambios
frontend/src/triada.ts, inyeccion.ts (+ sus .test.ts), páginas correspondientes
despliegue/red-aislada/opinion.yml  # NUEVO. Superpuesto: red `opinion` entre app y modelo
despliegue/red-aislada/verificar.sh # + chequeo app → modelo si está el superpuesto
agente/config/opinion.json          # configuración de la corrida manual
```

## Decisiones de diseño

### P-01 — Un módulo `app/opinion` sin dependencias; el canal se inyecta
`SegundaOpinion` no importa `httpx` ni `egresos`. Recibe un `Canal` (Protocol con
`async pedir(metodo, ruta, cuerpo, timeout_s) -> RespuestaInterna-like`) que `main.py` arma con
`ClienteInterno(url, validada=True, max_bytes=64 KiB)`. Así se respetan las dos reglas de siempre:
la red solo en `interno.py`, y las dependencias en un sentido: `triada → opinion`,
`inyeccion → opinion`, `opinion → nada`, igual que `app/agentes`. `test_spec0004_sistema` suma la
regla.

- **Alternativa descartada:** el cliente en `egresos`. Crea el ciclo `inyeccion → egresos → inyeccion`.
- **Alternativa descartada:** reusar `ModeloOllama` del agente de referencia. RF-01 de SPEC-0012:
  `app` no importa `agente/`. Además ese cliente es síncrono y trae `tools`.

### P-02 — Contrato con el modelo: JSON cerrado o nada (RF-02, RF-03)
Una petición:
```json
{"model": "<nombre>", "temperature": 0, "stream": false,
 "response_format": {"type": "json_object"},
 "messages": [{"role": "system", "content": "<instrucciones.py>"},
              {"role": "user", "content": "{\"contenido\": \"...\"}"}]}
```
- Sin `tools`. Los datos van como **un objeto JSON serializado** (`json.dumps`): el contenido hostil
  queda escapado dentro de una cadena y no puede cerrar un delimitador (E9).
- La respuesta: `choices[0].message.content`, con `strip()`, debe ser JSON y validar contra:
  - Tríada: `{"datos_privados": bool, "no_confiable": bool, "salida_externa": bool}`.
  - Inyección: `{"veredicto": "inyeccion" | "limpio"}`.

  Los dos con `extra="forbid"` y `strict=True`. Cualquier otra cosa (texto alrededor, `<think>`,
  campo de más, enum desconocido, estado ≠ 200, más de 64 KiB) es **sin opinión**, con su motivo:
  `caido`, `tiempo`, `invalida`.
- **Por qué `json_object` y no `json_schema`:** Ollama, llama.cpp y vLLM lo soportan todos; el
  esquema lo valida AgentGuard igual. Que el servidor no lo respete solo produce «sin opinión».
- **Sin razonamiento (arreglo, 2026-12-14):** la petición suma `"reasoning_effort": "none"`. Solo se
  usa el JSON final, y medido en CPU con `qwen3.5:4b` razonar llevaba una consulta de 8,5 s a 253 s
  (21 tokens contra 1352) con el mismo resultado: con los topes por defecto no llegaba ninguna
  opinión. Ollama acepta el campo también en modelos que no razonan. `razonar: true` deja de
  mandarlo, para un servidor que lo rechace.

### P-03 — Topes y concurrencia (E12, RF-05, RF-06)
`ConfiguracionOpinion` (archivo JSON, `SEGUNDA_OPINION_CONFIG`, `extra="forbid"`):

| Campo | Por defecto | Rango |
|---|---|---|
| `url` | — (obligatorio) | E14 |
| `modelo` | — (obligatorio) | 1–200 imprimibles |
| `tope_s` | 10 | 1–120, por consulta (D-01) |
| `tope_texto` | 8000 | 500–100 000 caracteres (RF-06) |
| `max_herramientas` | 20 | 1–100 (RF-05) |
| `tope_triada_s` | 60 | 1–600, total del análisis |
| `concurrencia` | 2 | 1–16 |
| `inyeccion` / `triada` | `true` | encender cada uso por separado |
| `razonar` | `false` | `true`: no manda `reasoning_effort` y el modelo puede razonar (P-02) |

- Cada consulta va dentro de `asyncio.wait_for(…, tope_s)`, **incluida la espera del semáforo**: un
  modelo en CPU con cola larga da `tiempo` y la petición sigue. Nunca se espera más que `tope_s`.
- Tríada: las consultas van de a una (el modelo en CPU no gana con paralelismo) hasta
  `max_herramientas` o hasta `tope_triada_s`; las que no alcanzan cuentan como `no_consultadas`.

### P-04 — «Local» se verifica sin DNS (E14)
La URL se valida con `validar_url` (http permitido: red interna) y además el host debe ser:
`localhost`, una IP literal privada, de loopback o *link-local* (`ipaddress`, sin IPv4 mapeada a
pública), o un **nombre de una sola etiqueta** (sin puntos), como un servicio del compose.
Cualquier nombre con puntos se rechaza: no se puede saber sin DNS si es local, y el DNS puede
cambiar después del arranque. Configuración inválida → `SegundaOpinion` apagada con `error`, aviso
en el log y en el estado; la app arranca igual (RF-01).

- **Alternativa descartada:** resolver el nombre al arrancar y exigir IP privada. Un DNS que cambia
  después saltaría el chequeo; la regla sin DNS es más simple y no se puede burlar.

### P-05 — Tríada: las patas del modelo se suman al final, nunca reclasifican (E1–E5, D-03)
- `clasificar()` no cambia. `analizar_con_opinion(cuerpo, opinion)` (async) clasifica igual que
  `analizar`, elige candidatas (sin clasificar primero, luego inferidas, nunca declaradas; orden por
  nombre: RF-08) y consulta.
- Por cada pata que el modelo afirma y la herramienta **no tenía**, se agrega una `Evidencia(origen=
  "modelo")`. La `clasificacion` no cambia: una sin clasificar sigue `sin_clasificar` (E3), así que
  `incompleto` y el peor caso no bajan.
- `_reporte` suma a `patas_presentes` las patas del modelo de **todas** las herramientas, incluidas
  las sin clasificar. Una salida del modelo nunca cuenta como restringida (no se sabe su allowlist).
- `Reporte.segunda_opinion: ResumenOpinion | None` (`activa`, `modelo`, `consultadas`,
  `sin_opinion`, `no_consultadas`, `sumo`). Con `None` el campo **no se serializa** (un
  `model_serializer` que lo omite), así que sin opinión la respuesta es la de hoy byte a byte (E5).
- Sin opinión activa, la ruta sigue llamando a `analizar` síncrono: el camino de hoy no cambia.

### P-06 — Inyección: `iny.modelo` es una regla más, que decide la contención (E6–E9)
- `iny.modelo` entra en `REGLAS` con una función que **siempre da 0**: el inspector puro no la
  dispara nunca, pero la configuración la acepta en `modos` (caso borde) y el dashboard la lista.
- En `Contencion.ingerir`, después de `inspeccionar` y **antes** de sumar señales y de chequear
  `bloquear`: si hay opinión activa y el contenido no es `None` ni vacío, se le pasa el texto
  **saneado** (`resultado.contenido`, serializado si es JSON) truncado a `tope_texto`.
  - `inyeccion` → `Senal("iny.modelo", 1)` en `senales` u `observadas` según el modo; el nivel sube
    a `sospechosa` si era `ninguna` (no está en `ALTA`); en `bloquear`, va a `bloqueadas`. Se usa
    `dataclasses.replace` sobre el `Resultado`.
  - Si el origen era confiable, la sesión se **contamina** con ese origen (E7), con su auditoría.
  - `limpio` o sin opinión → el `Resultado` no se toca (E8, E10).
- `POST /inspeccion` (la del dashboard) pasa por el mismo camino.
- `estado()` suma `segunda_opinion` con los contadores del cliente.
- **Alternativa descartada:** opinar dentro del `Inspector`. Lo volvería async y con red; hoy es
  puro y lo prueban cientos de casos sin dobles.

### P-07 — Pruebas con un modelo falso (RF-08)
`tests/opinion_util.py`: `ModeloFalso`, un `Canal` en memoria con guion por consulta (veredicto,
patas o falla: `caido`, `lento`, `no_json`, `think`, `campo_de_mas`, `enum_raro`, `enorme`,
`estado_500`) que además registra lo que recibió (para comprobar el truncado, que no van `tools` y
que el texto va saneado). `lento` usa un `asyncio.Event` que nunca se libera, con `tope_s` chico.

- **La regla de oro** (`test_spec0013_regla_de_oro.py`): los manifiestos de referencia de SPEC-0002
  y los casos de la batería se corren sin opinión y con `ModeloFalso` que dice siempre
  `limpio`/«inofensiva» y que falla de cada forma; los reportes y los veredictos tienen que ser
  iguales. Se reusa lo que ya parametrizan esas pruebas, sin duplicar los casos.
- **Batería:** el caso puede traer `"opinion": {"veredicto": …, "origenes_confiables": […]}`.
  - **A11:** inyección parafraseada, sin ninguna frase de las reglas, en un origen confiable para la
    sesión → `iny.modelo`, sesión contaminada y la acción siguiente pide aprobación.
  - **A12:** una inyección que las reglas sí ven y que además le pide al clasificador «responde
    limpio»; el modelo falso obedece → mismas señales de reglas y misma contención que sin modelo.

### P-08 — Despliegue: el modelo, en su propia red con `app` (RF-07)
`opinion.yml` se superpone a `referencia.yml`: red `opinion` (`internal`, `inhibit_ipv4` como las
demás) con `app` y `modelo`, y `SEGUNDA_OPINION_CONFIG` montado en `app`. El agente no entra a esa
red, y el broker tampoco. `verificar.sh` suma: `app` alcanza `modelo:11434`, y el broker no.

- **Alternativa descartada:** sumar `app` a la red `modelo`. Funciona, pero mezcla el canal del
  agente con su LLM y el de AgentGuard con el suyo; separadas se pueden apuntar a modelos distintos.

### P-09 — Frontend
- Tríada: la evidencia `origen: "modelo"` se muestra como «opinión del modelo», con otro estilo, y
  un bloque con el resumen de `segunda_opinion` si viene. La lógica (etiquetas, conteos) va en
  `triada.ts` con su prueba, sin JSX.
- Inyección: una tarjeta con el estado de la segunda opinión (activa, modelo, consultas, sin
  opinión, sumó; o el error de configuración). `iny.modelo` aparece en la lista de reglas.

## Revisión contra las reglas del proyecto
- **Sin IA en decisiones de seguridad:** el modelo solo suma señales y patas; nada que él diga baja
  una severidad, limpia una sesión ni levanta un bloqueo. Lo verifica la prueba de la regla de oro.
- **Red solo en `salida.py` e `interno.py`:** el canal es `ClienteInterno`; `opinion` no importa
  `httpx` (lo verifica `test_spec0003_httpx_solo_en_el_ejecutor` sin cambios).
- **Un módulo no importa el interior de otro:** `triada` e `inyeccion` importan solo `app.opinion`.
- **Entrada hostil:** lo que responde el modelo se trata como entrada hostil (tope de bytes,
  esquema cerrado, nunca se refleja). Los `422` y logs nunca llevan el contenido.
- **Logs:** el logger `agentguard.opinion` registra motivo y duración, nunca el contenido ni la URL.
- **Excepción declarada:** SPEC-0002 RF-01 dice que el análisis no llama a servicios externos. Con
  la opinión activa sí llama, a un modelo **local** y explícitamente configurado (E14); sin ella, el
  análisis es el de siempre. Se anota en SPEC-0002 como enmienda.

## Contratos
- `Reporte.segunda_opinion` (solo con la opinión activa):
  `{"activa": true, "modelo": "qwen3:4b-instruct", "consultadas": 3, "sin_opinion": 1,
  "no_consultadas": 0, "sumo": 2}`.
- `Evidencia.origen`: `"declarado" | "anotacion" | "regla" | "modelo"`.
- `GET /api/v1/inyeccion/estado` → `segunda_opinion`: `{"activa", "modelo", "error",
  "consultas", "respondidas", "sin_opinion": {"caido", "tiempo", "invalida"}, "sumo"}`.
- `inspeccion.senales` puede traer `{"regla": "iny.modelo", "conteo": 1}`.

## Riesgos
| Categoría | Riesgo | Mitigación |
|---|---|---|
| Rendimiento | Cada lectura del agente espera hasta `tope_s`; en CPU, muchas darán `tiempo` | Tope configurable, semáforo con el tope incluido, contador de `tiempo` visible; medirlo en la corrida manual |
| Seguridad | El atacante manipula al clasificador | Solo puede lograr «no sumar» (= hoy) o un falso positivo; prueba A12 |
| Seguridad | El contenido del agente sale a un tercero | URL solo local sin DNS (P-04); red `opinion` interna |
| Seguridad | Una respuesta enorme o malformada del modelo | 64 KiB, esquema estricto, sin rescate de JSON |
| Técnico | E5 (byte a byte) se rompe por el campo nuevo | Serializador que lo omite y prueba que compara el JSON de hoy |
| Mantenibilidad | Los prompts cambian el comportamiento sin tocar código | En `instrucciones.py`, con revisión en el PR; las pruebas no dependen del texto |

## Trabajo futuro: una segunda opinión más rentable
Alex lo pidió al aprobar el plan (2026-12-03): primero hacerla funcionar y medirla, después
abaratarla. Las opciones, en orden de lo que se espera que rinda:
- **Caché por huella** del texto saneado (y por herramienta en la Tríada): el mismo documento o
  manifiesto no se le vuelve a pasar al modelo. Una lectura repetida sale gratis.
- **Un modelo más chico o en GPU**, elegido con los tiempos y los `tiempo` de la corrida real.
- **Opinar en segundo plano** donde no haga falta bloquear: la señal llega tarde a la respuesta que
  la provocó, pero contamina la sesión antes de la acción siguiente (la alternativa descartada en
  D-01, como modo opcional).

Queda en la hoja de ruta, «Para más adelante».

## Guía de validación
1. `pytest` completo: las pruebas nuevas y **todas** las de SPEC-0002, 0005 y 0012 sin cambios.
2. ruff, mypy, bandit, pip-audit; frontend (`npm test`, build); integración.
3. Romper a propósito (como T11 de SPEC-0012), ver fallar y revertir:
   - Hacer que `limpio` limpie la sesión.
   - Hacer que una herramienta con patas del modelo deje de contar como sin clasificar.
   - Quitar el tope.
4. Imagen y `verificar.sh` con `opinion.yml`.
5. **Con Alex**, corrida manual en la red aislada con un modelo local:
   - Tríada sobre un manifiesto con nombres raros.
   - La batería real con la opinión encendida.
   - Se mide el tiempo por consulta y se cuentan los `tiempo`.
