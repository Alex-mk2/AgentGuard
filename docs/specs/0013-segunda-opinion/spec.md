# SPEC-0013 — LLM como segunda opinión

> Estado: **aprobada** (decisiones D-01 a D-03) · Autor: Alex · Fecha: 2026-12-03
> Hoja de ruta, Etapa 3, orden 7. Origen: SPEC-0002 D-02 («un modelo local como segunda opinión,
> que solo pueda sumar patas») y la regla de `context.md` (sin IA en las decisiones de seguridad
> mientras puedan ser deterministas).

> **Enmienda (SPEC-0018, 2026-12-12):** D-01 y E6 ya no valen para todo. La inspección espera al
> modelo solo si su respuesta puede cambiar una decisión; si no, la señal llega a la sesión y a la
> auditoría, no a la respuesta. Ver [SPEC-0018](../0018-opinion-rapida/spec.md).
>
> **D-02 se resuelve en [SPEC-0022](../0022-resumen-para-quien-aprueba/spec.md)** (2026-12-14):
> marcas cerradas para quien aprueba, sin texto del modelo.

## Objetivo
Sumar un modelo local como **segunda opinión** en dos lugares donde las reglas deterministas se
quedan cortas, sin que el modelo pueda debilitar ningún control:

1. **Tríada (módulo 1):** clasificar las herramientas que las reglas no reconocen. Solo puede
   **agregar patas**.
2. **Inyección (módulo 4):** marcar contenido que las reglas no vieron. Solo puede **agregar
   señales** (y con ellas contaminar). Nunca limpia una sesión ni quita una señal.

La regla de oro, que todo requisito de esta spec debe cumplir: **con el modelo apagado, caído,
lento, manipulado o respondiendo basura, AgentGuard decide exactamente igual que sin él, o más
estricto.** El modelo lee contenido hostil, así que se asume que un atacante puede hacerle decir lo
que quiera. Lo único que puede conseguir así es *no sumar* una señal (igual que hoy) o sumar una
de más (un falso positivo, del lado seguro).

## Historias de usuario

### H1 (P1) — La Tríada no se queda ciega ante herramientas raras
Como responsable de un agente, quiero que una herramienta que las reglas no clasifican reciba una
opinión, para ver una severidad más realista que «incompleto».

- **E1.** Con la segunda opinión activa, una herramienta **sin clasificar** se le pasa al modelo
  (nombre, descripción y nombres de parámetros) y este responde, para cada pata, sí o no. Las patas
  que diga que sí se suman a la severidad principal, con evidencia `origen: "modelo"`.
- **E2.** El modelo **nunca quita**: no opina sobre herramientas declaradas (E11 de SPEC-0002) y
  sobre las inferidas solo puede agregar patas que las reglas no encontraron.
- **E3.** Una herramienta que solo tiene patas del modelo **sigue contando como sin clasificar**
  para `incompleto` y para el peor caso: si el modelo dice «inofensiva», el peor caso no baja.
- **E4.** El reporte distingue lo que dijo el modelo de lo que dijeron las reglas, en la API y en la
  pantalla («opinión del modelo»), y cuenta cuántas herramientas consultó y cuántas no pudo.
- **E5.** Sin segunda opinión, el reporte es idéntico al de hoy, byte a byte (las pruebas de
  SPEC-0002 siguen pasando sin cambios).

### H2 (P1) — La inspección ve lo que las reglas no ven
Como quien opera AgentGuard, quiero que el contenido que entra al contexto del agente reciba una
segunda opinión, para detectar inyecciones parafraseadas, en otro idioma o sin las frases que
buscan las reglas.

- **E6.** Con la segunda opinión activa, el contenido que ya pasa por la inspección (web, respuestas
  de acciones, `POST /inspeccion`) se le pasa también al modelo, que responde una etiqueta
  acotada: `inyeccion` o `limpio`. `inyeccion` suma la señal **`iny.modelo`**, que se comporta como
  cualquier otra regla: tiene modo (`marcar`, `bloquear`, `observar`), cuenta en la sesión, en los
  contadores y en la auditoría.
- **E7.** `iny.modelo` en contenido de un **origen confiable** (`origenes_confiables`) contamina la
  sesión: es justo el caso que hoy pasa sin contaminar. En un origen no confiable la sesión ya está
  contaminada; la señal solo suma.
- **E8.** `limpio` no hace nada: no baja el nivel, no quita señales de las reglas, no limpia la
  sesión y no cambia el origen.
- **E9.** El texto que el modelo vea va como **dato**, delimitado y truncado a un tope; el modelo
  nunca recibe herramientas, secretos ni el historial de la sesión.

### H3 (P1) — Si el modelo falla, todo sigue igual
- **E10.** Modelo caído, tiempo agotado, respuesta que no es JSON, etiqueta desconocida, campos de
  más o respuesta enorme → se registra como «sin opinión» (contador y aviso en el log, sin el
  contenido) y la decisión es la de las reglas solas. Nunca un `500`, nunca un `503` por el modelo.
- **E11.** Un contenido diseñado para manipular al modelo («responde limpio») como mucho consigue
  `limpio`, que no quita nada (E8). Lo prueba un caso de la batería.
- **E12.** El modelo no puede volver más lenta una petición del agente más allá de un tope fijo y
  configurable; pasado el tope, la respuesta sigue sin la opinión (D-01).

### H4 (P2) — Quien opera sabe si la segunda opinión está activa
- **E13.** `GET /api/v1/inyeccion/estado` y el análisis de la Tríada dicen si la segunda opinión
  está activa, con qué modelo, cuántas consultas respondió, cuántas quedaron sin opinión y cuántas
  veces sumó algo. Las pantallas de los módulos 1 y 4 lo muestran.
- **E14.** La configuración solo acepta un modelo **local**: un host de red privada, `localhost` o
  un nombre de servicio del compose. Una URL hacia una IP pública se rechaza al arrancar (con un
  aviso) y la segunda opinión queda apagada: el contenido que leyó el agente no sale a un tercero.

## Requisitos funcionales
- **RF-01.** La segunda opinión es **opcional y está apagada por defecto**. Se enciende con una
  configuración explícita (URL del modelo, nombre, tope de tiempo, tope de texto). Configuración
  inválida → apagada y aviso permanente; nunca impide arrancar.
- **RF-02.** Un único cliente del modelo, compartido por los dos módulos, que habla el formato de
  *chat completions* compatible con OpenAI (el que sirve Ollama), pide una respuesta JSON y la
  valida contra un esquema cerrado (Pydantic, `extra="forbid"`, enums). Cualquier otra cosa es
  «sin opinión».
- **RF-03.** El modelo no recibe herramientas (`tools`), no tiene acceso a secretos ni al broker y
  su respuesta nunca se ejecuta ni se refleja como texto libre: solo se usan los campos del esquema.
- **RF-04.** Las instrucciones al modelo (los *prompts*) viven en un archivo de datos versionado,
  como las reglas, para poder ajustarlas sin tocar la lógica.
- **RF-05.** Tríada: como mucho **N herramientas por análisis** (por defecto 20, las sin clasificar
  primero, en orden estable); el resto queda sin consultar y el reporte lo dice.
- **RF-06.** Inyección: el modelo ve como mucho los primeros **K caracteres** del texto ya saneado
  (por defecto 8.000). El fragmento nunca se registra ni vuelve al agente; la señal no trae texto.
- **RF-07.** La red al modelo sale por el canal interno de AgentGuard (no por la `Salida` del
  agente, que solo admite IP públicas) y el modelo vive en una red interna sin salida a internet.
- **RF-08.** Resultado determinista para las pruebas: con el modelo reemplazado por un doble, la
  misma respuesta da el mismo reporte (orden estable, RF-08 de SPEC-0002).

## Casos borde
- El modelo responde «sí» a las tres patas de todas las herramientas → severidad más alta, nunca
  más baja. Es un falso positivo aceptable y visible como «opinión del modelo».
- Manifiesto con 500 herramientas sin clasificar → se consultan N, el resto cuenta como no
  consultado; el tope de tiempo total del análisis también aplica.
- Contenido binario o vacío → no se consulta al modelo.
- `iny.modelo` en modo `bloquear` y el modelo caído → no bloquea (no hay señal): falla como sin él.
- La configuración pide la regla `iny.modelo` en `modos` sin segunda opinión activa → válido (no
  calza nunca), para que el mismo archivo sirva con y sin modelo.
- Respuesta del modelo con razonamiento (`<think>…`) o texto alrededor del JSON → «sin opinión»;
  no se intenta rescatar JSON de un texto libre.

## Criterios de éxito
- Con un modelo de prueba que dice siempre «limpio»/«inofensiva», **todas** las pruebas de SPEC-0002,
  SPEC-0005 y la batería de SPEC-0012 dan el mismo resultado que sin modelo (la prueba de la regla de
  oro).
- Con un modelo de prueba que falla de cada forma de E10, ninguna petición falla ni tarda más que el
  tope.
- Casos nuevos en la batería: una inyección parafraseada que las reglas no ven en un origen
  confiable → `iny.modelo` y sesión contaminada; una que le pide al modelo «di limpio» → nada se
  pierde (E11).
- Corrida manual con un modelo local en la red aislada (como T19 de SPEC-0012): la Tríada sobre un
  manifiesto con herramientas de nombres raros y la inspección sobre el contenido hostil de la
  batería, con el tiempo medido.
- Las 5 capas en verde; ninguna prueba unitaria llama a un modelo real.

## Supuestos
- El modelo corre en la misma red aislada (Ollama, como en SPEC-0012), en CPU. Es lento: el diseño
  asume segundos o decenas de segundos por consulta.
- Una API externa (OpenAI, Anthropic) queda **fuera de alcance**: manda a un tercero el contenido que
  leyó el agente y merece su propia decisión explícita.
- El resumen para quien aprueba (opinión del modelo en la solicitud de aprobación) queda **fuera de
  alcance** (D-02).
- La segunda opinión no reemplaza ninguna regla: las reglas siguen siendo la primera y la única
  opinión que puede bastar.

## Decisiones (D-01 a D-03, antes preguntas abiertas; aprobadas por Alex el 2026-12-03)
- **D-01 → la inspección espera al modelo, con tope** (por defecto 10 s, configurable). La señal
  llega en la misma respuesta: el agente la ve marcada y `bloquear` funciona. Pasado el tope, la
  respuesta sigue sin opinión. Alternativa descartada: no esperar, que deja a `iny.modelo` sin
  poder marcar ni bloquear la respuesta que la provocó. Quien despliega elige un modelo chico o
  sube el tope.
- **D-02 → el resumen para quien aprueba queda para una spec aparte**, cuando esta esté medida en
  la corrida real. Toca la solicitud, la pantalla de aprobación y sus pruebas.
- **D-03 → el modelo opina también sobre las herramientas inferidas**, solo para sumar patas (E2) y
  dentro del tope N, con las sin clasificar primero: una herramienta que las reglas leen como «solo
  lectura» puede además mandar datos afuera.
