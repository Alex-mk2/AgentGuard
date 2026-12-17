# Plan — SPEC-0025 Bandeja de aprobación al día

> Estado: **aprobado** (2026-12-16)

## Contexto
React sin librerías de estado ni de rutas; la lógica vive en `.ts` y se prueba con `node --test`.
En el backend solo cambia cómo `app/identidad` renueva una sesión. Sin migraciones ni
dependencias nuevas.

## Estructura
| Archivo | Cambio |
|---|---|
| `backend/app/identidad/dependencias.py` | lee `X-AgentGuard-Automatica` y pasa `renovar` |
| `backend/app/identidad/servicio.py`, `almacen.py` | `renovar: bool = True` en la validación |
| `backend/tests/dobles/personas.py` | el doble respeta `renovar` |
| `backend/tests/test_spec0025_sesion.py` | nuevo: E14, E15, RF-06 |
| `backend/tests/test_spec0009_integracion.py` o uno propio | la sentencia contra Postgres |
| `frontend/src/bandeja.ts` + `bandeja.test.ts` | nuevo: la lógica de las tarjetas |
| `frontend/src/api/cliente.ts` | `consultaAutomatica(ruta)`: un `obtener` marcado |
| `frontend/src/aprobacion.ts` | cifra «Vencidas» (E10, E11) |
| `frontend/src/paginas/Aprobacion.tsx` | ciclo de actualización y tarjetas |
| `frontend/src/App.tsx` | contador marcado y al día con la bandeja |
| `frontend/src/paginas/Ingreso.tsx`, `estilos.css` | ver la clave; tarjeta cerrada |
| `.claude/context.md`, `docs/specs/0009-identidad/spec.md` | las automáticas no renuevan |

## Contrato
`X-AgentGuard-Automatica: 1` en una ruta con sesión → se valida igual (vigencia, cuenta, rol,
CSRF) pero no se actualiza `usada`. Sin la cabecera, o con otro valor, todo como hoy.

```sql
UPDATE sesiones_personas s
   SET usada = CASE WHEN $5::boolean THEN $2::timestamptz ELSE s.usada END
  FROM personas p
 WHERE …las mismas condiciones…
```

## La lógica de las tarjetas (`bandeja.ts`)
`fusionar(tarjetas, recibidas)` devuelve las tarjetas a mostrar:
1. Las que ya estaban conservan su posición. Si siguen pendientes, toman los datos nuevos.
2. Si dejaron de estarlo, **conservan lo que mostraban** (parámetros, señales, opinión) y solo
   toman `estado`, `decidida_por` y `decidida`. Si ya no vienen en la respuesta, quedan cerradas
   como «ya no aparece».
3. Las pendientes nuevas van al final, marcadas como recién llegadas.

«Actualizar» y entrar a la pantalla reconstruyen la lista solo con las pendientes. Decidir quita
esa tarjeta y fusiona el resto: no limpia las otras cerradas.

## Decisiones
| # | Decisión | Por qué | Descartado |
|---|---|---|---|
| D-1 | Consultar cada **4 s** (3 s mientras se espera la opinión), un solo temporizador | cumple «5 s o menos» contando la respuesta | SSE o WebSocket: conexión permanente y código nuevo en el backend |
| D-2 | La marca es una cabecera | la pone el único cliente REST; un valor falso solo acorta la sesión | otra ruta sin renovación: duplica rutas |
| D-3 | La tarjeta cerrada conserva su contenido | la API borra los parámetros al decidir (SPEC-0006 E14) y la tarjeta se encogería | rellenar el alto con CSS: frágil |
| D-4 | El aviso de datos viejos (E9) reemplaza la línea de estado bajo el título | un párrafo nuevo encima movería los botones | otro `<p class="aviso">` |
| D-5 | El aviso del enlace (SPEC-0021) no aparece si la solicitud ya tiene tarjeta | por lo mismo: la tarjeta ya lo dice | — |
| D-6 | La bandeja le pasa el número de pendientes al menú con un evento, como `EVENTO_SIN_SESION` | E2 sin subir el estado ni duplicar consultas | un contexto de React |
| D-7 | Solo se aplica una respuesta si la lista llegó bien; al decidir se descartan las que iban en camino | RF-02 | cancelar con `AbortController`: hace lo mismo con más piezas |

## Cambios tras la evaluación independiente
| # | Decisión | Por qué |
|---|---|---|
| D-8 | El ciclo de actualización sale del componente a `frontend/src/cicloBandeja.ts`, con reloj, visibilidad y cliente REST inyectados | las pruebas no veían el ciclo: se podían quitar sus protecciones y seguían en verde (RF-04) |
| D-9 | Lo que llega después (opinión, página de firma) ocupa su sitio desde el principio: las variantes se apilan en una celda de rejilla y la más alta fija el alto | E17 a cualquier ancho, sin medir nada |
| D-10 | El tiempo y el texto de cierre van en una línea propia, sin saltos | en la cabecera, un texto más largo la partía en dos (E7) |
| D-11 | Los botones y el enlace de una tarjeta usan `aria-disabled`, no `disabled` | deshabilitar de verdad tira el foco al `body` (E4) |
| D-12 | Con tarjetas pendientes, una actualización automática no cambia los avisos de encima | E17 |

## Revisión de reglas
- Red saliente, dependencias entre módulos y migraciones: sin cambios.
- Seguridad: la única superficie nueva es la cabecera, que solo restringe (RF-06). La
  actualización automática solo lee (RF-01). Ninguna decisión de seguridad pasa por el frontend.
- Sin excepciones a `context.md`.

## Riesgos
| Riesgo | Mitigación |
|---|---|
| Que llegue la opinión del modelo agranda su tarjeta y mueve las de abajo. **Ya pasa hoy** (SPEC-0022) | se deja; no lo introduce este cambio |
| En una pantalla angosta, el texto de cierre puede ocupar dos líneas y mover algo | texto corto; revisarlo en la validación manual |
| Más líneas en el log de acceso (~30 por minuto y pestaña) | solo con la pantalla visible |
| Una sesión ahora sí vence mirando la bandeja | es lo decidido en P-1; se ve el ingreso |

## Pruebas y validación
- **Unitarias:** `fusionar` (orden, cerradas, ausentes, nuevas, decidida), cifra «Vencidas»
  (la prueba que sumaba las canceladas cambia a propósito), cabecera en `consultaAutomatica`,
  sesión que no se renueva y sí vence.
- **Integración:** la sentencia con `renovar` falso y verdadero.
- **A mano, con la demo** (`docker compose -f demo/compose.yml run --rm --build demo`): la
  solicitud aparece sola (CE-1); con una nota escrita, vencer otra anterior (CE-2); negar y mirar
  «Vencidas» (CE-3); pegar y ver la clave (CE-4); pestaña oculta y API detenida (E3, E9).
- **Evaluación independiente** (Fase 6) antes de la validación.
