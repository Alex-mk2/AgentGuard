# SPEC-0022 — Resumen del modelo para quien aprueba

> Estado: **aprobada** (2026-12-14, D-01 y D-02) · Autor: Alex · Fecha: 2026-12-14
> [Hoja de ruta](../hoja-de-ruta.md), «Para más adelante». Es lo que
> [SPEC-0013](../0013-segunda-opinion/spec.md) dejó fuera (D-02). Usa la segunda opinión de
> SPEC-0013 y el segundo plano de [SPEC-0018](../0018-opinion-rapida/spec.md).

## Objetivo
Que quien decide una solicitud tenga una **pista sobre la acción pendiente**, rotulada como opinión
del modelo, para fijarse en lo que un JSON largo o en otro idioma puede esconder.

La regla de oro: **la opinión no decide nada.** No aprueba, no niega, no cambia el estado, el
vencimiento ni la firma, y nunca dice que una acción es segura. Lo que lee el modelo lo escribió el
agente, que puede estar manipulado, así que se asume que un atacante controla lo que el modelo
responde. Lo más que puede conseguir es que falte una marca (igual que hoy) o que sobre una.

## Situación actual
La tarjeta de una solicitud muestra agente, método, destino, motivo, origen de la contaminación,
señales de la sesión y parámetros. El modelo solo opina sobre el contenido que **entra** al agente;
sobre la acción que **sale** no dice nada.

## Historias de usuario

### H1 (P1) — Ver qué le llamó la atención al modelo
- **E1.** Con la segunda opinión activa, cada solicitud nueva se le consulta al modelo, que responde
  sí o no a tres marcas cerradas:
  - `datos_sensibles`: los parámetros parecen llevar datos personales, credenciales o información
    interna;
  - `destructiva`: pide borrar, sobrescribir o cambiar permisos, accesos o configuración;
  - `dirige`: los parámetros traen texto que da órdenes a un modelo o intenta convencer a quien
    aprueba.
- **E2.** La tarjeta muestra las marcas con un texto escrito por AgentGuard, bajo el rótulo
  «Opinión del modelo». Del modelo no se muestra ningún texto.
- **E3.** Sin marcas, la tarjeta dice que el modelo no marcó nada y que eso no significa que la
  acción sea segura. Nunca en verde ni con un ícono de aprobado.
- **E4.** La tarjeta distingue «consultando», «con marcas», «sin marcas» y «sin opinión» (el modelo
  no respondió o respondió algo inválido).

### H2 (P1) — La opinión no estorba
- **E5.** El `202` del agente no espera al modelo. La consulta va en segundo plano y cede ante las
  que sí deciden (SPEC-0018 E4).
- **E6.** La opinión aparece en la bandeja abierta sin recargar la página y sin borrar la nota que
  la persona esté escribiendo.
- **E7.** Se puede aprobar o negar en cualquier momento, con la opinión o sin ella. Una respuesta
  que llega después de decidida la solicitud se descarta.

### H3 (P2) — Queda constancia
- **E8.** La opinión se guarda con la solicitud y se ve en las decididas. La auditoría de la
  decisión dice qué marcas tenía delante quien decidió.
- **E9.** `GET /api/v1/aprobacion/estado` dice si la opinión está activa para las aprobaciones.

## Requisitos funcionales
- **RF-01.** Se apaga y enciende en `SEGUNDA_OPINION_CONFIG` con `aprobacion`, igual que `triada` e
  `inyeccion`. Sin ese archivo, la API y la pantalla quedan como hoy.
- **RF-02.** La respuesta se valida contra un esquema cerrado (`extra="forbid"`, booleanos
  estrictos). Cualquier otra cosa es «sin opinión».
- **RF-03.** El modelo recibe solo método, destino y parámetros **tal como los ve quien aprueba**
  (ya saneados y truncados), como dato. No recibe secretos, ids de sesión ni herramientas.
- **RF-04.** El agente nunca ve la opinión: ni en el `202` ni al consultar su solicitud. Si la
  viera, podría probar redacciones hasta que el modelo no marque nada.
- **RF-05.** El aviso por webhook no cambia.
- **RF-06.** Una falla del modelo o al guardar la opinión no produce `5xx` ni afecta a la
  solicitud.

## Casos borde
- El mismo pedido repetido con la solicitud aún pendiente devuelve la misma solicitud: no se vuelve
  a consultar.
- La app se reinicia con una consulta en curso → la solicitud queda «sin opinión»; no puede quedar
  «consultando» para siempre.
- Parámetros vacíos → se consulta igual: el destino y el método bastan para `destructiva`.
- Cola del segundo plano llena → «sin opinión», contada como descartada.
- Modelo que marca las tres siempre → ruido visible, nunca una decisión distinta.

## Fuera de alcance
- Texto libre escrito por el modelo (D-01).
- Entregar al modelo el contenido que contaminó la sesión (D-02).
- La página de firma del broker: el proceso principal no puede poner nada en ella (SPEC-0015). Quien
  firma ve la opinión en el dashboard, donde aprueba después de firmar.

## Criterios de éxito
- Con un modelo de prueba que no marca nada, que marca todo, que está caído y que responde basura,
  las pruebas de SPEC-0006, 0014, 0015 y 0021 pasan sin cambiar sus aserciones de decisión.
- Con el modelo colgado, el `202` tarda lo mismo que sin modelo.
- El `202` y la consulta del agente no contienen la opinión.
- Corrida manual con un modelo real: tiempo hasta que aparece y qué marca en los casos de la batería.
- Las 5 capas en verde; ninguna prueba unitaria llama a un modelo real.

## Supuestos
- `aprobacion` viene encendido cuando hay segunda opinión, como `triada` e `inyeccion`. El modelo es
  local (SPEC-0013 E14).

## Riesgos
- **Poco valor:** quien aprueba ya ve todo lo que ve el modelo, y un 4B se pierde las paráfrasis
  (A11 de la batería). Es una ayuda para no saltarse algo, no un control.
- **Confianza de más:** «no marcó nada» puede leerse como visto bueno. Lo mitiga el texto de E3.

## Decisiones (antes preguntas abiertas; aprobadas por Alex el 2026-12-14)
- **D-01 → tres marcas cerradas**, sin texto del modelo. Alternativa descartada: una o dos frases
  rotuladas; quien manipuló al agente podría escribir lo que lee la persona, y cambiaría RF-03 de
  SPEC-0013.
- **D-02 → el modelo lee solo la acción.** Alternativa descartada: además el contenido que
  contaminó la sesión; obliga a guardar contenido de terceros en la base.
