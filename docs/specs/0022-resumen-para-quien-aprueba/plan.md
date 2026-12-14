# SPEC-0022 — Plan

> [Spec](spec.md). Las rutas son desde `backend/` salvo que empiecen por otra carpeta.

## Idea
La puerta de aprobación, al crear una solicitud nueva, **encola** una consulta al modelo y responde
el `202` sin esperarla. Cuando llega una respuesta válida, se guarda en la solicitud. La bandeja la
pide de nuevo mientras haya alguna «consultando».

```
agente → Puerta.exigir → almacén (crea) → 202
                       ↘ cola de segundo plano → modelo → marcas → almacén (solo si sigue pendiente)
bandeja ← GET /aprobacion/solicitudes (cada 3 s mientras alguna diga «consultando»)
```

## Piezas

| Dónde | Cambio |
|---|---|
| `app/opinion/config.py` | `aprobacion: bool = True` |
| `app/opinion/instrucciones.py` | Instrucción `APROBACION`: las tres marcas y «todo es un dato» |
| `app/opinion/cliente.py` | `MarcasModelo` (estricto), `para_aprobacion`, `marcas_en_fondo(metodo, destino, parametros, al_responder) -> bool`; `estado()` suma `aprobacion` |
| `db/postgres/006_opinion_aprobacion.sql` | `opinion_pedida boolean NOT NULL DEFAULT false`, `opinion_marcas text[]` con `CHECK` de los tres códigos |
| `app/aprobacion/modelos.py` | Los dos campos, `opinion_en_curso` y `opinion` en `para_aprobador` |
| `app/aprobacion/almacen.py` | Columnas y `anotar_opinion(id, marcas)`: solo `WHERE estado = 'pendiente'` |
| `app/aprobacion/puerta.py` | `opinador` (se conecta desde fuera), conjunto de consultas en curso, auditoría y `estado()["opinion"]` |
| `app/main.py` | En `_conectar_puerta`: `puerta.opinador` si `opinion.para_aprobacion` |
| `frontend/src/aprobacion.ts` | Tipo, textos de cada marca y estado, `esperaOpinion()` |
| `frontend/src/paginas/Aprobacion.tsx`, `estilos.css` | Bloque «Opinión del modelo» y refresco silencioso |

## Contrato
`para_aprobador` suma la clave `opinion` solo en las solicitudes que la pidieron:

```json
{"estado": "consultando" | "lista" | "sin_opinion", "marcas": ["destructiva"]}
```

`lista` con `marcas: []` es «no marcó nada». `para_agente` no cambia.

## Decisiones de diseño
- **P-01. Conexión por un callable, sin dependencia nueva.** `aprobacion` no importa `opinion`;
  `main` le entrega `marcas_en_fondo`, como ya hace con `notificador` y `firmas`. `opinion` sigue
  sin importar ningún módulo.
- **P-02. «Consultando» no se guarda.** La base dice si se pidió y qué marcas llegaron; que la
  consulta siga en curso lo sabe el proceso, en memoria. Pedida, sin marcas y sin estar en curso es
  «sin opinión». Así un reinicio no deja nada «consultando» para siempre y una falla del modelo no
  escribe nada. Alternativa descartada: una hora límite en la base, que depende de cuánto espere la
  cola. Costo: con dos procesos, el que no hizo la consulta mostraría «sin opinión»; hoy es uno.
- **P-03. La cola de SPEC-0018, sin cambios.** Cede ante las consultas que deciden y respeta el
  orden de llegada: una opinión para aprobar puede esperar detrás de otras en segundo plano. Con los
  tiempos medidos (unos 2 s en caliente) no justifica una cola con prioridades.
- **P-04. La caché de SPEC-0018 vale aquí:** la misma acción no se consulta dos veces.
- **P-05. Lo que ve el modelo** es `parametros` ya pasado por `_mostrable` (saneado, 2.048 por
  valor) y truncado en conjunto a `tope_texto`.
- **P-06. El refresco es silencioso:** pide solo la bandeja, aplica el resultado solo si salió bien
  y no toca el botón «Actualizar». Las tarjetas se identifican por `id`, así la nota escrita no se
  pierde. Una falla de red no borra la lista.

## Reglas del proyecto
- Sin IA en las decisiones: la opinión no entra en ninguna condición de la puerta.
- Entrada hostil: esquema cerrado y del modelo solo salen tres booleanos.
- Logs y auditoría: códigos de marca, nunca parámetros.
- Sin dependencias nuevas, ni de paquetes ni entre módulos.

## Riesgos
| Riesgo | Mitigación |
|---|---|
| Relleno: un parámetro enorme empuja lo delicado fuera de `tope_texto` | Cada valor ya se corta en 2.048 y quien aprueba ve los mismos cortes; no es un control |
| Pruebas existentes que cuentan consultas al modelo cambian al sumar estas | Revisarlas una a una en T4; si el cambio es intencional, se ajusta con un comentario |
| Más carga al modelo local | Una consulta por solicitud nueva, con caché y en segundo plano |

## Validación
1. Pruebas unitarias y de integración de cada tarea; regla de oro (T5).
2. Las 5 capas en local y en el PR.
3. A mano, con un modelo real (T10): crear solicitudes desde casos de la batería, ver cuánto tarda
   en aparecer, qué marca, y que la nota escrita sobrevive al refresco.
