# Hoja de ruta de specs

> Specs candidatas después de los 5 módulos (SPEC-0001 a SPEC-0006). Autor: Alex · Fecha: 2026-11-28.
> El orden es una recomendación, no un compromiso. El número se asigna al abrir cada spec con el
> flujo `sdd-feature-workflow`; al abrirla o descartarla, se actualiza su fila aquí.

## Etapa 1 — Que AgentGuard proteja agentes reales

| Orden | Spec | Qué resuelve | Tamaño | Origen |
|---|---|---|---|---|
| 1 | **[SPEC-0007 — Servidor MCP (JSON-RPC)](0007-servidor-mcp/spec.md)** · hecha (PR #17) | Hoy un agente habla REST con AgentGuard. Con un servidor MCP (Streamable HTTP: `initialize`, `tools/list`, `tools/call`, `ping`), cualquier cliente MCP (Claude Desktop, Claude Code, Cursor o un agente propio) se conecta como a un servidor más, y cada llamada pasa por los 5 módulos. Decisión tomada (D-01): devuelve «pendiente» y la misma llamada consume el boleto por huella al aprobarse. | Medio | SPEC-0004 (catálogo MCP sin ejecución JSON-RPC) |
| 2 | **[SPEC-0008 — Despliegue con red aislada](0008-red-aislada/spec.md)** · hecha (PR #19) | Un `docker-compose` de ejemplo donde el runtime del agente solo alcanza a AgentGuard por la red. Demuestra que el control de egresos no se puede saltar saliendo directo. | Chico | Supuesto de SPEC-0004 |

## Etapa 2 — Cerrar huecos de seguridad

| Orden | Spec | Qué resuelve | Tamaño | Origen |
|---|---|---|---|---|
| 3 | **[SPEC-0009 — Identidad en el dashboard](0009-identidad/spec.md)** · hecha (PR #25) | Hoy todo usa un único token de administración compartido. Con usuarios reales, cada decisión queda registrada con quién la tomó. Desbloquea la aprobación de a dos, el historial de análisis de la Tríada y el contador de pendientes en el menú. | Medio | SPEC-0006 (fuera de alcance), SPEC-0002 D-03 |
| 4 | **[SPEC-0010 — Secret Broker en su propio proceso](0010-broker-aparte/spec.md)** · hecha (PR #27) | Saca las credenciales de la superficie del resto del monolito. Es la mitigación que de verdad resuelve la concentración de credenciales, el riesgo abierto más serio. | Grande (toca la arquitectura) | Revisión de riesgos del 2026-11-25, opción 6 |
| 5 | **[SPEC-0011 — Gestor de secretos externo](0011-gestor-secretos/spec.md)** · hecha (PR #28) | Vault o Secret Manager como nueva `FuenteSecretos`, con credenciales de vida corta. Conviene después de la 4. | Medio | Revisión de riesgos del 2026-11-25, opciones 4 y 5 |

## Etapa 3 — Integración con LLM

Rige la regla de `context.md`: sin IA en las decisiones de seguridad mientras puedan ser
deterministas. Un modelo puede **sumar** señales, nunca **quitarlas**. No tiene herramientas ni
acceso a secretos, devuelve una etiqueta acotada (nunca texto libre que algo ejecute) y, si falla o
responde algo inválido, todo sigue como sin él. Se prefiere un modelo local; una API externa es
opcional y explícita, porque envía a un tercero el contenido que leyó el agente.

| Orden | Spec | Qué resuelve | Tamaño | Origen |
|---|---|---|---|---|
| 6 | **[SPEC-0012 — Agente de referencia con LLM y batería de ataques](0012-agente-referencia/spec.md)** · hecha (PR #29) | Un agente real conectado por MCP que lee la web, crea issues y publica, más inyecciones armadas en páginas, respuestas de APIs y documentos. Demuestra de punta a punta que la sesión se contamina, que la acción pide aprobación y que el secreto nunca llega al modelo. Requiere la SPEC-0007. | Medio | — |
| 7 | **[SPEC-0013 — LLM como segunda opinión](0013-segunda-opinion/spec.md)** · hecha (PR #32, cierre en #33) | Primero en la Tríada: clasificar las herramientas que las reglas no reconocen (solo puede agregar patas). Después en Inyección: marcar contenido que las reglas no vieron (nunca limpia una sesión contaminada). El resumen para quien aprueba quedó para una spec aparte (D-02). | Medio | SPEC-0002 D-02 |

## Para más adelante

| Spec | Qué resuelve | Origen |
|---|---|---|
| **[SPEC-0026 — Banco de pruebas](0026-banco-pruebas/spec.md)** · hecha (PR #74, [resultados](0026-banco-pruebas/resultados.md)) | Cuántos ataques consiguen su efecto sin AgentGuard y cuántos con él, con un modelo real. | SPEC-0012 (fuera de alcance) |
| Sandbox de ejecución de código | Ejecutar código del agente en un servicio aparte, sin el socket de Docker en AgentGuard. Grande y de riesgo alto. | SPEC-0005 D-03 |
| **[SPEC-0020 — Escaneo programado de la imagen publicada](0020-escaneo-imagen/spec.md)** · implementada, falta validarla tras integrar | Avisar cuando la imagen ya publicada queda vulnerable, sin esperar a que se toque el repo. | SPEC-0019 (riesgo) |
| **[SPEC-0017 — Sesiones de contención en Postgres](0017-sesiones-postgres/spec.md)** · hecha (PR #45, validada a mano) | Que un reinicio no limpie sesiones contaminadas: hoy la implícita y la de un cliente MCP que reinicializa empiezan limpias. | SPEC-0005 RF-04 |
| **[SPEC-0021 — Aprobar con un clic desde la notificación](0021-aprobar-con-un-clic/spec.md)** · implementada, falta la validación manual | El aviso lleva un enlace que abre la solicitud lista para decidir. Aprobar desde el propio enlace se descartó (D-01): sería una credencial que circula por el canal. | SPEC-0006 (fuera de alcance) |
| **[SPEC-0023 — Historial de auditoría](0023-historial-auditoria/spec.md)** · implementada, faltan las mediciones y la validación manual | Qué pidió cada agente, qué se le permitió o negó y quién lo decidió, guardado en la base y consultable en el dashboard. | SPEC-0003 D-03 |
| **[SPEC-0024 — Demo de un comando](0024-demo/spec.md)** · hecha, PR #63 | Ver un ataque contenido con un solo comando y sin configurar nada: un agente simulado obedece una inyección y la persona decide en el dashboard. | Publicación del proyecto (Alex, 2026-12-14) |
| CD | Despliegue automático desde `main`. La primera mitad, publicar la imagen, es la [SPEC-0019](0019-publicar-imagen/spec.md) (hecha, PR #50); desplegar espera a tener un servidor. | Fundación |
| **[SPEC-0016 — TLS mutuo entre `app` y el broker](0016-canal-tls/spec.md)** · hecha (PR #43), validada a mano el 2026-12-11 | Que el token de servicio no viaje en claro dentro de la red interna y que el broker pueda vivir en otra máquina. Incluye la gestión de certificados (CA propia, rotación). | SPEC-0010 D-03 |
| Credenciales dinámicas por petición | Que el broker pida al gestor una credencial distinta por acción (GitHub App, motores de bases), con vencimiento propio. Necesita un destino concreto. | SPEC-0011 D-02 |
| AWS o GCP Secret Manager | Otra `FuenteSecretos` con la identidad de la nube en vez de AppRole. | SPEC-0011 (fuera de alcance) |
| **[SPEC-0022 — Resumen del modelo para quien aprueba](0022-resumen-para-quien-aprueba/spec.md)** · implementada, falta la validación manual | La opinión del modelo, rotulada como tal, en la solicitud de aprobación. Después de medir la segunda opinión en la corrida real. | SPEC-0013 D-02 |
| **[SPEC-0018 — Segunda opinión más rápida](0018-opinion-rapida/spec.md)** · hecha (PR #46, validada a mano) | Caché por huella, segundo plano cuando la respuesta ya no cambia nada y modelo caliente al arrancar. Un modelo más chico o en GPU queda como decisión del despliegue. | SPEC-0013 (Alex, 2026-12-03) |
| **[SPEC-0014 — Aprobación verificada por el broker](0014-aprobacion-broker/spec.md)** · hecha (PR #35), validada a mano el 2026-12-10 | Que el broker exija por su cuenta la firma (passkey) de quien aprueba las acciones `siempre`, así un proceso principal comprometido tampoco puede *usarlas* sin una persona. | SPEC-0010 (riesgo residual) |
| **[SPEC-0015 — Lo que se firma, visto fuera del frontend](0015-firma-en-el-broker/spec.md)** · hecha (PR #40), validada a mano el 2026-12-10 | Que la persona vea lo que aprueba en algo que no sirve el proceso principal, para cerrar el engaño en vivo que SPEC-0014 deja abierto. | SPEC-0014 (riesgo residual) |
