# SPEC-0017 — Sesiones de contención en Postgres

> Estado: **aprobada** (decisiones D-01 y D-02) · Autor: Alex · Fecha: 2026-12-11
> [Hoja de ruta](../hoja-de-ruta.md), «Para más adelante». Reemplaza el supuesto de
> [SPEC-0005](../0005-contencion-inyeccion/spec.md) RF-04 y [SPEC-0007](../0007-servidor-mcp/spec.md)
> RF-05 de que las sesiones pueden vivir en memoria.

## Objetivo
Que reiniciar AgentGuard **no limpie ninguna sesión contaminada**.

SPEC-0005 RF-04 dejó las sesiones en memoria porque «lo que no se encuentra falla cerrado, así que
perderlo nunca reabre una sesión contaminada». Eso solo es cierto para una parte:

| Sesión | Tras un reinicio hoy | ¿Se pierde la contención? |
|---|---|---|
| Explícita (`X-AgentGuard-Sesion`) | `409 Sesión desconocida` | No, mientras el runtime no abra otra con el mismo contexto |
| Implícita (sin cabecera) | Se crea de nuevo, **limpia** | **Sí** |
| MCP | `404`; el cliente reinicializa y recibe una **limpia** | **Sí**: el modelo conserva en su contexto lo que había leído |

En los dos últimos casos, una inyección que ya entró al contexto recupera las acciones con efecto sin
que nadie apruebe nada. Comprobado el 2026-12-11 con la sesión implícita y con una sesión abierta de
nuevo; para el cliente MCP se desprende de SPEC-0007 RF-05. Cualquier reinicio basta: una
actualización, una caída o un cambio de configuración.

### Qué protege y qué no
- **Protege contra la pérdida de la marca** por un reinicio, una actualización o una caída del
  proceso.
- **No protege contra quien puede escribir en la base.** Podría borrar la marca; la base ya es de
  confianza para las aprobaciones y las cuentas.
- **No cambia cuánto dura una sesión.** Sigue venciendo por inactividad (30 min por defecto), y el
  tiempo que AgentGuard estuvo abajo cuenta como inactividad.

## Historias de usuario

### H1 (P1) — La contaminación sobrevive a un reinicio
Como responsable del despliegue, quiero que una sesión contaminada siga contaminada tras reiniciar,
para que un reinicio no le devuelva las acciones con efecto a un contexto que ya leyó contenido no
confiable.

- **E1.** La sesión implícita contaminada sigue contaminada: la siguiente acción con efecto pide
  aprobación o se niega, igual que antes del reinicio.
- **E2.** Una sesión explícita sigue sirviendo con el mismo id, con su contaminación y con sus
  límites de `acciones` y `hosts`.
- **E3.** Una sesión MCP sigue válida: el mismo `Mcp-Session-Id` no recibe `404`, conserva la versión
  de protocolo negociada y su contaminación.
- **E4.** La marca queda guardada **antes** de que el contenido no confiable llegue al agente. Un
  corte entre las dos cosas nunca deja al agente con el contenido y la sesión limpia.
- **E5.** Cerrar una sesión o que venza la elimina también de la base, y cancela sus solicitudes de
  aprobación pendientes (SPEC-0006 E11), aunque haya vencido con AgentGuard apagado.

### H2 (P1) — Sin base no se ejecuta a ciegas
Como responsable, quiero que AgentGuard no ejecute nada cuando no puede saber si la sesión está
contaminada.

- **E6.** Con la base caída, todo lo que pasa por la contención responde `503`: acciones del broker,
  egreso web, inspección, apertura y cierre de sesiones, y MCP (D-01).
- **E7.** Si la base falla **después** de haber enviado una acción, el contenido de la respuesta no
  se entrega. El error dice que la acción se envió y no invita a reintentar (D-02).
- **E8.** `GET /api/v1/health` sigue en `200` sin base, como hoy (SPEC-0001 D-01).

### H3 (P2) — Quien opera ve y limpia las mismas sesiones
- **E9.** `/modulos/inyeccion` muestra tras un reinicio las sesiones que siguen vigentes, y un
  aprobador puede cerrar ahí la implícita con un botón (hoy solo se puede por la API). Las
  explícitas y las MCP las cierra su runtime: el dashboard no tiene su id. Sin esto, la implícita
  contaminada de un agente activo no tendría cómo limpiarse, porque cada petición renueva su plazo.

## Casos borde
- **Reinicio más largo que el TTL.** La sesión venció: se elimina y la implícita empieza limpia.
- **Dos peticiones a la vez en la misma sesión.** La que contamina vale para toda acción con efecto
  que se autorice después; la primera contaminación es la que se conserva (como hoy).
- **La configuración cambió entre reinicios.** Si el agente ya no tiene una acción o un host que la
  sesión permitía, manda la configuración actual. Si el agente ya no existe, sus sesiones vencen.
- **Cambió el TTL.** Vale el nuevo para las sesiones guardadas.
- **Topes** (100 sesiones por agente y 10.000 en total): cuentan las guardadas, así que un reinicio
  no los repone.
- **Reloj.** El vencimiento no puede depender de un reloj que empiece de cero en cada proceso.
- **Primer arranque con esta versión.** Las sesiones en memoria de la versión anterior se pierden
  una última vez; se documenta.

## Requisitos funcionales
- **RF-01.** Se persisten las sesiones implícitas, las explícitas y las MCP, con su agente, sus
  límites, su contaminación (origen y hora), las señales vistas (regla y conteo) y su último uso.
- **RF-02.** La base **no** guarda contenido, parámetros ni el id de una sesión explícita o MCP en
  claro: es una capacidad del runtime, así que se guarda su SHA-256, como en las aprobaciones.
- **RF-03.** Autorizar una acción usa el estado vigente de la sesión: ninguna copia en memoria puede
  dar por limpia una sesión que la base tiene contaminada.
- **RF-04.** Si el estado no se puede leer o guardar, falla cerrado (E6, E7). Nunca se vuelve a las
  sesiones en memoria por su cuenta.
- **RF-05.** Las sesiones vencidas se eliminan de la base sin intervención.
- **RF-06.** La tabla llega con una migración nueva, que la app aplica como las demás.
- **RF-07.** La API, las cabeceras y los códigos de las sesiones no cambian para el agente.

## Criterios de éxito
- **CE-1.** Para los tres tipos de sesión: contaminar, reiniciar y comprobar que la acción con efecto
  sigue sin ejecutarse. Una prueba por tipo, que hoy falla para la implícita y la MCP.
- **CE-2.** Con la base caída, ninguna acción sale a la red (se comprueba con el doble de la salida).
- **CE-3.** La latencia p50 de una acción sube menos de 5 ms con la base local.
- **CE-4.** Las 5 capas en verde, con pruebas `test_spec0017_*` para E1–E9 y los casos borde, y de
  integración contra Postgres.

## Supuestos
- Sigue habiendo **un solo proceso `app`**. Guardar las sesiones no habilita varias réplicas: los
  límites por minuto siguen en memoria.
- Postgres ya es obligatorio (`DATABASE_URL`): no se agrega una dependencia ni un modo sin base.
- Los contadores de `/inyeccion/estado` siguen siendo «desde el arranque».

## Fuera de alcance
- Varias réplicas de `app` y los límites por minuto compartidos.
- Persistir los anuncios y firmas del broker (SPEC-0015): se siguen perdiendo al reiniciarlo, y eso
  falla cerrado.
- Un historial de sesiones cerradas para auditoría; el log ya registra cada evento.

## Decisiones (D-01 y D-02, antes preguntas abiertas; aprobadas por Alex el 2026-12-11)
- **D-01 → con la base caída, `503` en todo lo que pasa por la contención** (E6). Sin poder leer la
  sesión no se sabe si está contaminada, y sin poder escribirla una lectura entregaría contenido sin
  marcarlo. Se pierde disponibilidad: hoy una lectura funciona sin base. Descartado seguir en
  memoria y guardar al volver la base, porque un reinicio durante la caída volvería a limpiar
  sesiones.
- **D-02 → si la base falla después de enviar, la respuesta no se entrega** y el error es no
  reintentable y dice que la acción se envió (E7). Descartado marcar la sesión antes de enviar:
  un envío que falla la dejaría contaminada sin motivo.
