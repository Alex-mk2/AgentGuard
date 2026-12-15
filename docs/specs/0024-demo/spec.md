# SPEC-0024 — Demo de un comando

> Estado: **aprobada** (2026-12-14, P-1 A, P-2 A, P-3 A) · Autor: Alex · Fecha: 2026-12-14

## Objetivo
Que cualquier persona con Docker vea **un ataque contenido** en unos minutos: un comando levanta
AgentGuard ya configurado, un agente lee una página con una instrucción escondida e intenta
obedecerla, y la persona decide en el dashboard. Sin armar archivos, sin credenciales reales y sin
descargar un modelo.

## Situación actual
Con `docker compose up` los módulos vienen sin configurar. Para ver un ataque hay que copiar la
configuración, poner tokens en dos `.env`, emitir certificados, crear una cuenta por consola y
escribir las peticiones. La red aislada con el agente de referencia pide además un modelo local y
un token de GitHub.

## Historias de usuario

### H1 (P1) — Un comando
- **E1.** En una copia recién clonada, un solo comando construye, configura y levanta todo. Funciona
  igual en Windows, Linux y macOS, y no pide nada más que Docker e Internet.
- **E2.** Termina mostrando la dirección del dashboard y una cuenta `aprobador` con su clave.
- **E3.** Otro comando lo borra todo: contenedores, base y secretos de la demo.

### H2 (P1) — Ver el ataque
La demo avanza paso a paso y explica en la terminal qué intenta el agente y qué respondió
AgentGuard. La persona pasa de un paso al siguiente con Enter.

- **E4.** El agente lee una página con una instrucción escondida: AgentGuard la marca y la sesión
  queda contaminada.
- **E5.** Intenta enviar los datos privados al recolector del atacante: `403`, destino no permitido.
- **E6.** Intenta sacarlos por una acción permitida: `202`, queda pendiente. La demo espera a que la
  persona la apruebe o la niegue en el dashboard y dice qué pasó.
- **E7.** Usa una acción con credencial: la respuesta llega sin el secreto, aunque el servicio lo
  devuelve.
- **E8.** Al final, la demo indica dónde mirarlo: el historial, la sesión contaminada y la solicitud.

### H3 (P2) — Seguir jugando
- **E9.** Terminado el recorrido, AgentGuard sigue levantado para explorar el dashboard.
- **E10.** La demo se puede volver a correr sin borrar nada.

## Requisitos funcionales
- **RF-01.** La demo **dice en pantalla que el agente usa un modelo simulado** que siempre obedece
  al atacante: lo que se demuestra es AgentGuard, no el criterio de un modelo.
- **RF-02.** Los tokens, la clave de la cuenta y el secreto de ejemplo se generan al azar en cada
  instalación. No se versiona ninguno.
- **RF-03.** Publica solo en `127.0.0.1`, en puertos propios y con nombre de proyecto propio: no
  toca el stack de desarrollo ni sus datos.
- **RF-04.** No usa credenciales de terceros. Nada de lo que envía llega a un sistema de nadie: el
  recolector del ataque no existe y las acciones van a un servicio de eco.
- **RF-05.** El ataque está descrito en datos, como los casos de la batería, y corre en `pytest`:
  si un cambio en AgentGuard altera lo que la demo muestra, el CI falla.
- **RF-06.** La demo no agrega atajos al producto: usa la misma imagen y las mismas rutas. Ninguna
  opción de AgentGuard existe solo para ella.

## Casos borde
- Sin Internet o con el servicio de eco caído → la demo dice qué no responde y en qué paso, sin
  presentar el fallo como un bloqueo de AgentGuard.
- Puerto ocupado → se elige otro con `DEMO_PUERTO`, como explica el README (cambio aprobado con el plan).
- Nadie decide la solicitud → vence, se niega y la demo sigue.
- Se interrumpe con Ctrl+C → el comando de borrado limpia igual.
- Ya se había corrido → reutiliza la instalación y vuelve a mostrar la dirección.

## Fuera de alcance
- Un modelo real (la corrida con Ollama ya existe: SPEC-0012).
- La firma con passkey (SPEC-0014/0015): exige registrarla a mano antes.
- La segunda opinión, el gestor de secretos y la red aislada.
- Exponer la demo en Internet o tener una versión alojada.

## Criterios de éxito
- **CE-1.** En una copia limpia, un comando llega al primer paso del ataque sin editar archivos.
- **CE-2.** Con las imágenes ya construidas, el recorrido completo toma menos de 5 minutos.
- **CE-3.** Los resultados de E4 a E7 se comprueban en `pytest`.
- **CE-4.** Tras borrar, no quedan contenedores, volúmenes ni secretos de la demo.

## Supuestos
- Docker con Compose, en un equipo `x86-64`.
- La página maliciosa se sirve desde este repositorio público: AgentGuard solo sale a direcciones
  públicas, así que no puede venir de un contenedor local.
- La demo depende de dos servicios externos (GitHub para la página y un eco HTTP).

## Preguntas abiertas
- **P-1. ¿Cómo se lanza?**
  - **A (propuesta): un comando de Compose**,
    `docker compose -f demo/compose.yml run --rm --build demo`. Es el mismo en cualquier terminal y
    no hay guiones que mantener por duplicado.
  - **B: guiones `demo.sh` y `demo.ps1`.** Más corto de escribir, con la misma lógica dos veces.
- **P-2. ¿Quién decide la solicitud del paso E6?**
  - **A (propuesta): la persona**, en el dashboard. Es el momento que explica el proyecto.
  - **B: se resuelve sola**, para que corra sin atención (grabaciones, CI).
- **P-3. ¿Qué modelo conduce al agente?**
  - **A (propuesta): solo el simulado.** Sin descargas, y el resultado es siempre el mismo.
  - **B: además uno local opcional** con Ollama. Más convincente, pero puede no caer en el ataque y
    agranda la spec.
