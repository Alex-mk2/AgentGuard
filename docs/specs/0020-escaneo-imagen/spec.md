# SPEC-0020 — Escaneo programado de la imagen publicada

> Estado: **aprobada** (decisiones D-01 y D-02) · Autor: Alex · Fecha: 2026-12-13
> Sigue a la [SPEC-0019](../0019-publicar-imagen/spec.md), cuyo plan dejó anotado el riesgo.

## Objetivo
Enterarse cuando la imagen ya publicada queda vulnerable. Hoy Trivy corre en cada PR y al publicar:
una vulnerabilidad que se conozca después no la avisa nadie mientras no se toque el repo.

## Historias de usuario

### H1 (P1) — Escanear sin que nadie lo pida
Como responsable del proyecto, quiero que la imagen publicada se revise sola cada cierto tiempo,
para saber si lo que otros descargan sigue sano.

- **E1.** Según el calendario, se descarga `ghcr.io/alex-mk2/agentguard:main` y pasa por el mismo
  criterio que las otras capas: falla con HIGH o CRITICAL que tengan arreglo.
- **E2.** Se escanea la imagen publicada tal cual. No se construye ni se publica nada.
- **E3.** La corrida dice qué digest y qué commit revisó.
- **E4.** También se puede lanzar a mano.

### H2 (P1) — Que el aviso no se pierda
Como responsable del proyecto, quiero un aviso que siga ahí hasta que lo resuelva.

- **E5.** Si hay vulnerabilidades con arreglo, la corrida queda en rojo y queda abierto **un** issue
  con el digest, el commit, las vulnerabilidades y el enlace a la corrida.
- **E6.** Las corridas siguientes actualizan ese mismo issue; no abren otro.
- **E7.** Cuando un escaneo vuelve a salir limpio, el issue se cierra solo.
- **E8.** Si no se pudo escanear (registro o base de Trivy caídos), la corrida queda en rojo, pero el
  issue no se abre, ni se cambia, ni se cierra: no saber no es estar limpio ni estar vulnerable.

### H3 (P2) — Probar el aviso antes de necesitarlo
- **E9.** Se puede comprobar el camino completo (rojo, issue, cierre) sin esperar a que aparezca una
  vulnerabilidad real.

## Requisitos funcionales
- **RF-01.** El escaneo no tiene permisos de escritura. El permiso sobre issues lo tiene solo el
  trabajo que avisa, que no ejecuta la imagen ni Trivy.
- **RF-02.** Sin secretos ni tokens nuevos: basta el `GITHUB_TOKEN` de la corrida.
- **RF-03.** El criterio de vulnerabilidades sigue en un solo lugar (`despliegue/trivy.sh`); las
  capas que ya lo usan no cambian de comportamiento.
- **RF-04.** Acciones fijadas por SHA.
- **RF-05.** El README dice qué hacer cuando llega el aviso: corregir en un `fix/`, y al integrarlo se
  publica la imagen nueva.

## Casos borde
- La vulnerabilidad no tiene arreglo publicado: se lista en la corrida y no hay issue, como hoy.
- Alguien cierra el issue a mano y la vulnerabilidad sigue: la siguiente corrida abre otro.
- Una publicación ocurre mientras se escanea: se informa el digest que de verdad se revisó.
- Cambian las vulnerabilidades entre una corrida y otra: el issue muestra las actuales.

## Criterios de éxito
- Con una imagen vulnerable, la corrida deja exactamente un issue abierto, aunque se repita.
- Con la imagen sana, la corrida termina en verde en menos de 10 minutos y no deja issue.
- Una corrida programada ocurre sin intervención y revisa el digest que `main` tiene en ese momento.

## Supuestos y límites
- El repo es público: estas corridas no gastan minutos de la cuota.
- GitHub [puede atrasar o descartar corridas programadas](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)
  con mucha carga, y **las desactiva si el repo público pasa 60 días sin actividad**. Se documenta; no
  se evita.
- La tarea programada solo corre desde `main`: se prueba después de integrar.
- El issue es público. No revela nada que no se vea escaneando la imagen, que también es pública.

## Fuera de alcance
- Reconstruir sola la imagen: con la base y las dependencias fijadas, saldría igual. Las
  actualizaciones ya las propone Dependabot.
- Corregir la vulnerabilidad de forma automática.
- Escanear las etiquetas `sha-` anteriores o la imagen del agente de referencia.
- Avisos por correo propio, chat o webhook.

## Decisiones (antes preguntas abiertas P-A y P-B; aprobadas por Alex el 2026-12-13)
- **D-01 — Se avisa con un issue.** Se descartó quedarse solo con la corrida en rojo y el correo de
  GitHub: es más simple, pero el aviso se pasa por alto.
- **D-02 — Una vez al día.** Se descartó semanal: hasta 7 días de atraso en enterarse.
