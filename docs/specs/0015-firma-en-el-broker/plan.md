# SPEC-0015 — Plan

> Estado: **aprobado** (Alex, 2026-12-07) · Spec: [spec.md](spec.md) · Tareas: [tasks.md](tasks.md)

## Contexto técnico
- **Hoy la firma viaja por el proceso principal.** Al aprobar, el dashboard pide el desafío
  (`POST /aprobacion/solicitudes/{id}/desafio`), firma con `navigator.credentials.get` y manda la
  aserción con la decisión. `Puerta.decidir` la adelanta (`_revisar_firma`, P-04 de SPEC-0014), la
  guarda en `aprobaciones.firma`, y `Puerta.exigir` la entrega una vez (`tomar_firma`) para que
  `SecretBroker.ejecutar` se la pase a `EjecutorRemoto`. El broker la verifica con
  `Verificador.verificar` (`app/firma/verificador.py`) contra `APROBADORES_CONFIG.origenes`, que
  hoy es el origen del dashboard.
- **El desafío ya ata lo que se ejecuta:**
  `desafio(huella, agente, solicitud, vence)` (`app/firma/canonico.py`), con la huella calculada
  sobre los valores validados. Se reutiliza tal cual; cambia **quién** lo calcula y **dónde** se
  firma.
- **El broker** (`app/broker/servicio.py`) es una app FastAPI con un solo puerto (8001, el canal
  con token) que arranca `app.arranque.principal` con `uvicorn.run`. Sin base, un worker.
- **El principal no guarda los parámetros completos** (`Solicitud.parametros` es la versión
  saneada para mostrar, SPEC-0006 E14). Los valores completos solo existen mientras dura
  `SecretBroker.ejecutar`: el anuncio sale de ahí.
- **Los ids de solicitud** son `secrets.token_urlsafe(24)` (192 bits): sirven como llave de la
  página (RF-05) sin cambios.
- **uvicorn 0.55** acepta varios sockets en un mismo `Server` (`Server.run(sockets=[...])`), y el
  ASGI recibe el puerto local en `scope["server"]`, que no depende de lo que mande el cliente.
- **El frontend** es React con un solo build (`frontend/dist`) que sirve el principal. La lógica
  WebAuthn pura ya existe en `frontend/src/webauthn.ts`, con pruebas.

## Estructura
```
backend/app/firma/                  # sigue sin importar módulos (SPEC-0014 P-01)
  anuncios.py                       # NUEVO: Anuncios (memoria, topes, vencimiento): anunciar,
                                    #   firmar (origen de la página), consumir (al ejecutar)
  registro.py                       # NUEVO: desafíos de registro en memoria y el bloque a copiar
  aprobadores.py                    # `origenes` → `origenes_pagina`; `aprobadores` puede ir vacío
  verificador.py                    # se reduce: estado y consumo; la firma la verifica `anuncios`
  modelos.py                        # Anuncio, VistaAnuncio, EstadoVerificacion nuevo; fuera
                                    #   FirmaDecision y FirmaAprobacion
backend/app/broker/
  servicio.py                       # canal: POST/GET /interno/v1/anuncios; ejecutar con `solicitud`
  pagina.py                         # NUEVO: la app de la página (API /pagina/v1, estáticos, CSP)
  despacho.py                       # NUEVO: ASGI que reparte por puerto local (canal | página)
  __main__.py                       # dos sockets: PORT (8001) y FIRMA_PUERTO (8002)
backend/app/arranque.py             # `principal` acepta un segundo puerto
backend/app/secretos/
  canal.py                          # PedidoAnuncio, EstadoAnuncio; PedidoAccion.solicitud
  ejecutor.py, remoto.py            # anunciar, firmada_por; ejecutar(…, solicitud)
  broker.py                         # anuncia al quedar pendiente; pasa el id al ejecutar
backend/app/aprobacion/
  puerta.py                         # exigir devuelve el id; decidir consulta al broker (E6)
  rutas.py, almacen.py, modelos.py  # fuera el desafío, la firma en la decisión y `tomar_firma`
backend/app/identidad/              # fuera passkeys.py y sus rutas
backend/app/main.py                 # conecta Puerta.firmas con el ejecutor; fuera Passkeys
backend/db/postgres/004_firma_en_el_broker.sql   # NUEVO: DROP COLUMN firma, DROP TABLE passkeys
frontend/firma.html                 # NUEVO: la página del broker (sin React)
frontend/vite.firma.config.ts       # NUEVO: build aparte → frontend/dist-firma
frontend/src/firma/                 # NUEVO
  webauthn.ts (+ .test.ts)          # movido desde src/ (lo usa solo la página)
  pagina.ts (+ .test.ts)            # lógica pura: leer respuestas, texto visible, mensajes
  principal.ts                      # lo único que toca el DOM y navigator.credentials
frontend/src/paginas/Aprobacion.tsx # enlace «Revisar y firmar en el broker»; aprobar sin passkey
frontend/src/paginas/TuPasskey.tsx  # pasa a ser un enlace al registro y tu estado en el broker
frontend/src/paginas/Secretos.tsx   # dirección de la página y cuántos anuncios y firmas (E11)
Dockerfile                          # copia dist-firma; EXPOSE 8002
docker-compose.yml, despliegue/red-aislada/aprobadores.yml   # publica 127.0.0.1:8002
config/aprobadores.ejemplo.json     # `origenes_pagina`
despliegue/red-aislada/verificar.sh # sección 12 nueva
```

## Decisiones del plan
- **P-01 — Un proceso, dos sockets, un despacho por puerto.** `python -m app.broker` abre el
  socket del canal (`PORT`, 8001) y el de la página (`FIRMA_PUERTO`, 8002) y los sirve con un
  solo `uvicorn.Server`. La app servida es `Despacho`: mira `scope["server"][1]` y entrega al canal
  o a la página; otro puerto, `404`. Así las dos comparten la memoria de anuncios sin red entre
  ellas, y un puerto nunca sirve las rutas del otro (RF-01). El ciclo de vida (fuente de secretos,
  salida) sigue siendo el del canal. Se descartó correr dos `Server` con `asyncio.gather`: dos
  manejos de señales y dos ciclos de vida para un solo estado.
- **P-02 — El anuncio sale de `SecretBroker`, no de la puerta.** `aprobacion` no conoce el broker
  ni guarda los valores completos. `SecretBroker._aprobar` atrapa `Pendiente`; si la solicitud
  `requiere_firma`, llama a `ejecutor.anunciar(id, accion, valores, agente, vence)` y vuelve a
  lanzar `Pendiente` (el agente recibe su `202` de siempre). Un anuncio que falla se registra y no
  cambia la respuesta al agente: la solicitud queda sin poder firmarse (E1). Un reintento del
  agente vuelve a anunciar con los mismos datos, lo que repara un broker reiniciado.
- **P-03 — El broker decide todo lo que se firma.** El anuncio trae `{solicitud, agente,
  parametros, vence}` y la acción en la ruta. El broker valida los parámetros con **su**
  configuración (como al ejecutar), comprueba que la acción sea `siempre`, calcula la huella y el
  desafío y guarda `Anuncio(huella, agente, accion, valores, vence, firma=None)`. `vence` es el
  último momento en que la acción puede ejecutarse (vencimiento de la decisión más
  `minutos_boleto`); el broker lo acota a `ahora + 25 h 30 s` (el máximo de los dos más la
  tolerancia). Topes: 500 anuncios en total y 50 por agente (`429` pasado el tope); los vencidos se
  purgan en cada operación.
- **P-04 — Firmar en la página guarda la firma en el anuncio.** La página recibe la aserción y
  `Anuncios.firmar` la verifica con `verificar_asercion` (sin cambios), el desafío del anuncio, el
  `rp_id` y **`origenes_pagina`**. Si verifica, guarda `(usuario, credencial)`; nunca la aserción.
  Un anuncio ya firmado responde `409`. Motivos de rechazo para el log: `origen`, `credencial`,
  `firma`, `desafio`, `vencida`. `verificar_asercion` se ajusta para distinguir `origen` de
  `firma` (hoy los dos son `firma`).
- **P-05 — Ejecutar consume el anuncio.** `PedidoAccion.aprobacion` (la aserción) se reemplaza
  por `solicitud: str | None`. Para una `siempre` con la verificación activa, `Anuncios.consumir`
  exige: anuncio conocido (`desconocida`), firmado (`sin-firma`), mismo agente y misma huella de
  los valores recibidos (`desafio`), no vencido (`vencida`) y no usado (`usada`). Es síncrono: entre
  comprobar y marcar no hay `await` (igual que el `Verificador` de SPEC-0014). El anuncio usado se
  conserva marcado hasta su vencimiento, para que un segundo pedido dé `usada` y no `desconocida`.
- **P-06 — `Puerta.exigir` devuelve el id de la solicitud consumida.** Es lo que manda
  `EjecutorRemoto` al broker; el broker lo ignora en las acciones que no son `siempre`.
  `_firma()`, `tomar_firma` y la columna `firma` desaparecen.
- **P-07 — Aprobar pregunta al broker (E6).** `Puerta.firmas` es un callback que conecta `main`
  (`ejecutor.firmada_por`), como `Puerta.verificacion` hoy. `decidir(aprobar)` de una solicitud que
  `requiere_firma`: sin firma, `409` (`sin_firma`: «Todavía no la firmaste en el broker»); firmada
  por otro usuario, `409` (`otro_firmante`); broker caído, `503`. Negar no consulta. El cuerpo de la
  decisión deja de aceptar `firma` (`422` si llega). El principal no verifica nada: solo pregunta.
- **P-08 — `APROBADORES_CONFIG` cambia de forma.** `origenes` pasa a ser `origenes_pagina` (mismo
  patrón: https o `http://localhost`). Un archivo de SPEC-0014 con `origenes` es inválido
  (`extra=forbid`) y niega toda `siempre`, con un mensaje que dice qué renombrar (P-2: falla
  cerrado). `aprobadores` admite la lista vacía: así se arranca la primera vez para registrar la
  primera passkey, y con la lista vacía nadie puede firmar.
  ```json
  {"rp_id": "localhost", "origenes_pagina": ["http://localhost:8002"], "aprobadores": []}
  ```
- **P-09 — El registro en la página no tiene sesión.** La página no tiene login: quien firma se
  identifica por su passkey. Para registrar, la persona escribe su usuario del dashboard y un
  nombre; el broker da el desafío (memoria, 5 minutos, tope de 100) y, si el registro verifica con
  su origen, devuelve el bloque calculado por él. No guarda nada. La confianza sigue siendo del
  operador al copiar el bloque (SPEC-0014 P-06): lo que cambia es que el bloque ya no puede
  venir alterado por el proceso principal.
- **P-10 — La página es estática, sin React y con su propio build.** `frontend/firma.html` y
  `src/firma/principal.ts` (DOM con `textContent`, nunca `innerHTML`) se construyen con
  `vite.firma.config.ts` en `frontend/dist-firma`, con `modulePreload.polyfill: false` para no
  generar scripts en línea. `npm run build` construye los dos. La imagen copia `dist-firma` y solo
  el broker lo sirve; el principal sigue sirviendo solo `dist`. Rutas de la página: `GET /firmar` y
  `GET /registro` (el mismo `index.html`), `GET /assets/<nombre>` (solo nombres del build, sin
  rutas) y la API en `/pagina/v1`. El id va en el fragmento (`/firmar#<id>`): no llega a ningún
  log ni a un `Referer`.
- **P-11 — Cabeceras de la página.** `Content-Security-Policy: default-src 'none'; script-src
  'self'; style-src 'self'; connect-src 'self'; img-src 'self'; base-uri 'none'; form-action
  'none'; frame-ancestors 'none'`, más `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`,
  `Cross-Origin-Opener-Policy: same-origin`, `X-Content-Type-Options: nosniff` y
  `Cache-Control: no-store` en la API. Los `POST` exigen `Content-Type: application/json` y un
  `Origin` de `origenes_pagina`: otro sitio (el dashboard incluido) no puede ni intentarlo desde
  el navegador. Límite global de 60 pedidos por minuto en la API de la página.
- **P-12 — Lo que se muestra lo prepara la página como texto.** El broker devuelve los valores
  validados (los que ejecutará), el método, el host de la URL y la descripción de la acción de su
  configuración. La página marca los caracteres invisibles y de control (`⟨U+200B⟩`) y corta cada
  valor a 2000 caracteres con aviso. La lógica vive en `src/firma/pagina.ts` con pruebas.
- **P-13 — El dashboard se entera de la página por el informe del broker.** `EstadoVerificacion`
  cambia: `origenes` → `pagina` (el primer origen de la página), suma `usuarios` (los aprobadores
  del archivo, para que E10 diga si estás), `anuncios` y `firmas` (cuántos vigentes, E11). Sigue
  sin claves públicas. El enlace de E2 es `<pagina>/firmar#<id>` con `rel="noopener
  noreferrer"`.

## Modelo de datos
`004_firma_en_el_broker.sql`:
- `ALTER TABLE aprobaciones DROP COLUMN firma` (la firma vive en el broker, D-02).
- `DROP TABLE passkeys` (el registro pasa al broker, P-3).
- `aprobaciones.requiere_firma` se queda: dice qué solicitudes ofrecen el enlace.

En memoria del broker (`app/firma/anuncios.py`): `{solicitud → Anuncio}` con `accion`, `agente`,
`valores`, `huella`, `vence`, `firmante: (usuario, credencial) | None`, `usado: bool`.

## Contratos
**Canal (con token):**
- `POST /interno/v1/anuncios/{accion}` `{"solicitud", "agente", "parametros", "vence"}` → `201`
  (nuevo) o `200` (el mismo de antes); `409 codigo: "anuncio_distinto"`; `404 desconocida`;
  `422 parametros` o `no_siempre`; `429 limite`; `403 aprobacion` si la verificación está inválida.
- `GET /interno/v1/anuncios/{solicitud}` → `{"conocida": bool, "firmante": "usuario" | null}`.
- `POST /interno/v1/acciones/{id}` `{"agente", "parametros", "solicitud"?}`. Rechazo como hoy:
  `403 codigo: "aprobacion"`, `motivo` en `config | desconocida | sin-firma | desafio | vencida |
  usada`.

**Página (sin token, puerto propio):**
- `GET /pagina/v1/solicitudes/{id}` → `{"agente", "accion", "descripcion", "metodo", "host",
  "parametros": {...}, "vence", "desafio", "rp_id", "credenciales": [ids], "firmante": null |
  "usuario"}`. Desconocida o vencida: `404` con el mismo texto.
- `POST /pagina/v1/solicitudes/{id}/firma` `{"credencial", "autenticador", "cliente", "firma"}` →
  `200 {"usuario"}`; `403 {"detail", "motivo"}`; `409` ya firmada.
- `POST /pagina/v1/registro/desafio` `{"usuario", "nombre"}` → `{"id", "desafio", "rp_id",
  "usuario_id"}`.
- `POST /pagina/v1/registro` `{"id", "credencial", "cliente", "clave_publica", "algoritmo"}` →
  `{"bloque": {...}}`, listo para `aprobadores[].credenciales`.

**Principal:**
- `POST /api/v1/aprobacion/solicitudes/{id}/decision`: sin `firma`. Aprobar: `409` con `tipo`
  `sin_firma` u `otro_firmante`, o `503` si el broker no responde.
- Fuera: `POST /aprobacion/solicitudes/{id}/desafio` y `/api/v1/identidad/passkeys*`.
- `GET /api/v1/secretos/estado`: el bloque `aprobacion` con `pagina`, `usuarios`, `anuncios`,
  `firmas`.

## Riesgos
| Categoría | Riesgo | Mitigación |
|---|---|---|
| Seguridad | La página es superficie nueva del broker, el proceso con las credenciales | Puerto propio con despacho por socket, CSP sin scripts en línea, sin `innerHTML`, `Origin` y `Content-Type` en los POST, modelos cerrados, límite por minuto y pruebas de que el puerto de la página no sirve el canal ni al revés |
| Seguridad | Un principal comprometido inunda el broker de anuncios | Topes total y por agente, vencimiento acotado (P-03) y token del canal |
| Seguridad | La página muestra algo distinto de lo que se ejecuta | Lo mostrado, el desafío y la huella del consumo salen del mismo `Anuncio`; prueba de engaño en vivo (RF-07) |
| Técnico | Despacho por `scope["server"]` en pruebas y detrás de un proxy | Las pruebas usan la URL con puerto en `ASGITransport`; con proxy delante, el puerto local sigue siendo el del socket |
| Técnico | Muchas pruebas de SPEC-0014 afirman la firma por el dashboard | Se reescriben como cambio intencional, con un comentario y citado en el commit |
| Mantenibilidad | Segundo build del frontend | Una config de Vite aparte y el mismo `npm run build`; la lógica de la página con `node --test` |
| Operación | Un `APROBADORES_CONFIG` de SPEC-0014 deja de valer al actualizar | Falla cerrado con un mensaje que dice qué renombrar; README y plantilla actualizados |

## Guía de validación
1. **Unitarias:** `Anuncios` (anunciar, duplicado igual y distinto, topes, vencimiento, firmar con
   cada motivo, consumir con cada motivo, reuso); `APROBADORES_CONFIG` nuevo y el de SPEC-0014
   rechazado; página (cabeceras, `Origin`, `Content-Type`, límite, estáticos sin rutas, errores sin
   el valor); despacho (el canal en 8002 da `404` y la página en 8001 también); principal (anuncia al
   quedar pendiente, `409` al aprobar sin firma o con otro firmante, ejecuta con el id); flujo
   completo con el broker en `ASGITransport`; **engaño en vivo** (RF-07): la solicitud del principal
   muestra A, el anuncio es B, la firma con origen del dashboard da `403 origen` y solo la firma de
   la página sobre B ejecuta B; un principal que anuncia B y ejecuta A da `403 desafio`.
2. **Integración:** la migración 004 y que el almacén ya no lea `firma`.
3. **Frontend:** `src/firma/*.test.ts`, el resto sin regresiones y los dos builds.
4. **Red aislada:** `verificar.sh` con `aprobadores.yml`: el agente no alcanza la página; la
   página responde en `127.0.0.1:8002` con su CSP y `frame-ancestors 'none'`; `/interno/v1/estado`
   en el puerto de la página da `404`; desde `app`, anunciar y ejecutar sin firma da `403 sin-firma`.
5. **Manual con Alex** (junto con la T24 de SPEC-0014): registrar la passkey de Windows Hello en
   `http://localhost:8002/registro`, copiar el bloque, reiniciar el broker, pedir
   `github.borrar_repo`, abrir el enlace, firmar en la página, aprobar en el dashboard y ver que
   el broker registra al aprobador. Comprobar también que la página no carga dentro de un `iframe`.
6. **Las 5 capas** en verde.

## Excepciones a las reglas del proyecto
- **El broker suma rutas para personas** (SPEC-0010 lo dejaba sin ellas; SPEC-0014 D-01 descartó
  esta página). Justificado en D-01 de la spec: el control se apoya en el origen que escribe el
  navegador, y eso exige que la página la sirva un proceso que el principal no controla. Queda
  acotado a un puerto propio y a tres operaciones.
- **El broker sirve archivos estáticos** (el build de la página). Solo nombres del build y con la
  CSP de P-11.
- **Dependencias:** `identidad → {base, firma}` pasa a `identidad → {base}`. Ninguna nueva.
