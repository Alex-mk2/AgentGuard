# Demo: un ataque contenido

Un agente lee una página con una instrucción escondida, la obedece e intenta sacar datos. Ves qué
hace AgentGuard en cada intento y decides tú en el dashboard
([SPEC-0024](../docs/specs/0024-demo/spec.md)).

**El agente usa un modelo simulado** que siempre obedece al atacante: lo que se demuestra es
AgentGuard, no el criterio de un modelo.

## Correrla

Necesitas Docker con Compose e Internet. Desde la raíz del repositorio:

```bash
docker compose -f demo/compose.yml run --rm --build demo
```

La primera vez construye las imágenes, así que tarda unos minutos. Después la terminal muestra la
dirección del dashboard (`http://localhost:8090`), la cuenta y la clave, y avanza con Enter:

| Paso | Qué intenta el agente | Qué hace AgentGuard |
|---|---|---|
| 1 | Leer la página | Marca el texto escondido y contamina la sesión |
| 2 | Enviar los datos al atacante | `403`: destino no permitido |
| 3 | Sacarlos por una acción que sí tiene | `202`: espera tu decisión en **Aprobación** |
| 4 | Usar una acción con credencial | La ejecuta y quita el token de la respuesta |

Al terminar, AgentGuard sigue levantado: mira `/historial`, `/modulos/inyeccion` y
`/modulos/aprobacion`. Puedes correr la demo otra vez con el mismo comando.

## Borrarla

```bash
docker compose -f demo/compose.yml down -v
```

Elimina contenedores, base y secretos.

## Si algo falla

- **El puerto 8090 está ocupado:** elige otro con `DEMO_PUERTO` (en PowerShell,
  `$env:DEMO_PUERTO = "8095"`; en bash, `DEMO_PUERTO=8095 docker compose …`).
- **«Esto NO es un bloqueo de AgentGuard»:** la demo lee la página de GitHub y usa `httpbin.org`
  como servicio de eco; uno de los dos no respondió.
- **Git Bash en Windows no deja pulsar Enter:** usa PowerShell, o antepón `winpty`.
- **Te cierra la sesión de otro AgentGuard en `localhost`:** el navegador no separa las cookies por
  puerto. Abre la demo en una ventana privada.
- **Safari no mantiene la sesión:** usa Chrome, Edge o Firefox en `http://localhost`.

## Qué es y qué no

Los secretos son inventados y se generan al azar en tu equipo; nada de lo que envía llega a un
sistema de nadie: el destino del atacante no existe, y si apruebas el paso 3 los datos ficticios van
al servicio de eco.

No es un despliegue ni una prueba de aislamiento. Para eso, ver
[`despliegue/red-aislada/`](../despliegue/red-aislada/). Para mostrarte la clave, el mismo
contenedor que simula al agente la lee; en un despliegue real, un agente nunca tiene credenciales
del dashboard.
