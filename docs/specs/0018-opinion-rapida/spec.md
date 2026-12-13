# SPEC-0018 — Segunda opinión más rápida

> Estado: **aprobada** (decisiones D-01 y D-02) · Autor: Alex · Fecha: 2026-12-12
> Hoja de ruta, «Segunda opinión más rentable». Origen: las mediciones de SPEC-0013 T17 y el pedido
> del 2026-12-03. Enmienda a SPEC-0013 (D-01 y E6).

## Objetivo
Que la segunda opinión cueste mucho menos tiempo al agente **sin cambiar ninguna decisión**.

Medido en SPEC-0013 T17 (`qwen3:4b-instruct` en CPU): cada lectura suma unos 2,4 s, la primera con
el modelo frío tarda 25,7 s (pasa el tope de 10 s y se pierde la opinión) y cada herramienta de la
Tríada cuesta unos 12 s. Buena parte de esa espera no sirve para decidir: el egreso web contamina la
sesión **antes** de preguntarle al modelo, así que su respuesta ya no puede permitir ni negar nada.

La regla de oro de SPEC-0013 sigue valiendo: con el modelo apagado, caído, lento o manipulado,
AgentGuard decide igual que sin él, o más estricto.

## Historias de usuario

### H1 (P1) — No esperar al modelo cuando no cambia la decisión
Como quien opera un agente, quiero que no espere al modelo si la respuesta ya no puede cambiar lo
que AgentGuard permite, para que leer la web no cueste segundos de más.

La opinión **no puede cambiar una decisión** cuando `iny.modelo` está en `observar`, o está en
`marcar` y la sesión ya quedó contaminada (incluye todo el contenido de un origen no confiable).

- **E1.** En ese caso el contenido se entrega sin esperar y el modelo se consulta en segundo plano.
- **E2.** Si después dice `inyeccion`, `iny.modelo` se anota en la sesión, en los contadores y en la
  auditoría igual que hoy. No llega marcada en la respuesta que ya se entregó.
- **E3.** Cuando la opinión sí puede cambiar la decisión, se espera como hoy: origen confiable en
  una sesión limpia (puede contaminarla), modo `bloquear`, y `POST /inspeccion`, que pide el
  veredicto.
- **E4.** Una consulta en segundo plano nunca atrasa ni hace perder una que sí decide.
- **E5.** El segundo plano tiene un tope de consultas en espera. Pasado el tope, la consulta se
  descarta y se cuenta; la contención ya estaba aplicada.

### H2 (P1) — El mismo contenido no se consulta dos veces
Como quien opera AgentGuard, quiero que un documento o una herramienta ya evaluados no vuelvan al
modelo, para no pagar la espera otra vez.

- **E6.** Si lo que se le mandaría al modelo es idéntico a algo ya respondido, se usa esa respuesta
  sin consultarlo. Vale para la inspección y para la Tríada.
- **E7.** Solo se guardan respuestas válidas. «Sin opinión» (caído, tiempo, inválida) no se guarda.
- **E8.** Se guarda la huella SHA-256 y la etiqueta o las patas, nunca el contenido. La caché tiene
  un tope de entradas (sale la menos usada) y vive en memoria: un reinicio la vacía.
- **E9.** En la Tríada, lo que sale de la caché no gasta el cupo de herramientas ni el tiempo del
  análisis: repetir el análisis de un manifiesto grande llega cada vez más lejos.

### H3 (P2) — El modelo no está frío cuando se lo necesita
- **E10.** Al arrancar con la segunda opinión activa, AgentGuard hace una consulta de
  calentamiento en segundo plano, con un tope propio más largo. No demora el arranque y si falla solo
  queda en el log.
- **E11.** El despliegue de ejemplo (`opinion.yml`) deja el modelo cargado en memoria.

### H4 (P2) — Se ve cuánto ahorra
- **E12.** El estado y la pantalla del módulo 4 suman: respuestas desde la caché, consultas en
  segundo plano (pendientes y descartadas). El reporte de la Tríada dice cuántas salieron de la
  caché.

## Requisitos funcionales
- **RF-01.** La huella cubre el uso (Tríada o inspección), el modelo y los datos exactos que se le
  mandan, ya saneados y truncados.
- **RF-02.** La condición de «no puede cambiar la decisión» es determinista y sale solo del modo de
  `iny.modelo` y del estado de la sesión, nunca del contenido.
- **RF-03.** El trabajo en segundo plano no toca la contaminación de ninguna sesión: solo anota
  señales, cuenta y audita.
- **RF-04.** Al detenerse la app, las consultas pendientes se cancelan sin errores ni demoras.
- **RF-05.** Sin `SEGUNDA_OPINION_CONFIG` nada cambia: ni tareas, ni caché, ni calentamiento.

## Casos borde
- La base falla al anotar en segundo plano → se registra en el log; la respuesta ya se entregó y la
  contención ya estaba guardada.
- La sesión se cierra o vence antes de que responda el modelo → la señal no se anota en ninguna
  sesión nueva; el contador y la auditoría sí.
- El agente pide una acción que necesita aprobación antes de que responda el modelo → la solicitud
  muestra las señales conocidas en ese momento, sin `iny.modelo`.
- El mismo contenido llega a la vez dos veces → puede consultarse dos veces; no se coordina.
- Contenido que difiere solo después del tope de texto → misma huella, porque el modelo vería lo
  mismo.

## Criterios de éxito
- Con un modelo falso que tarda 5 s: una lectura web responde en menos de 500 ms y la señal aparece
  después en la sesión.
- La misma lectura por segunda vez no consulta al modelo; repetir un análisis de la Tríada sin
  cambios hace 0 consultas.
- En un origen confiable con sesión limpia, todo se comporta como hoy (espera, contamina, marca).
- La regla de oro y la batería de SPEC-0012 siguen dando el mismo resultado.
- Las 5 capas en verde; ninguna prueba unitaria llama a un modelo real.
- Corrida manual con el modelo real: tiempos comparados con los de T17.

## Supuestos
- Cambiar de modelo o de instrucciones exige reiniciar, así que la caché no necesita invalidarse.
- Que un acierto de caché sea más rápido revela, como mucho, que ese contenido ya se había leído. Se
  acepta.
- La caché en Postgres, un modelo más chico y la GPU quedan **fuera de alcance**: un 4B ya no
  detecta paráfrasis (A11), y el hardware es decisión del despliegue.

## Decisiones (antes preguntas abiertas P-A y P-B; aprobadas por Alex el 2026-12-12)
- **D-01 → no esperar viene activado.** A cambio, el contenido no confiable deja de llegar marcado
  con `iny.modelo`: la detección queda en la sesión y en la auditoría. Alternativa descartada:
  pedirlo en la configuración, que deja la latencia como está para quien no la toca.
- **D-02 → cuando no puede cambiar la decisión, se consulta igual en segundo plano.** Conserva el
  registro de las detecciones. Alternativa descartada: no consultar, que ahorra CPU y pierde ese
  registro.
