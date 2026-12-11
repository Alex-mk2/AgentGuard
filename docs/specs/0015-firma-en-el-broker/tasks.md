# SPEC-0015 — Tareas

> Spec: [spec.md](spec.md) · Plan: [plan.md](plan.md). Se marcan al terminarlas.

## Anuncios y firmas en memoria del broker (H1, H2; `app/firma` sigue sin dependencias)
- [x] **T1** `app/firma/webauthn.py`: `FirmaNoVerifica` distingue `origen` de `firma` (P-04).
  `test_spec0014_firma.py` ajusta el motivo esperado del caso de origen ajeno (cambio
  intencional, con comentario).
- [x] **T2** `app/firma/aprobadores.py`: `origenes` → `origenes_pagina`; `aprobadores` admite la
  lista vacía; un archivo con `origenes` da un error que dice qué renombrar (P-08). Pruebas de
  carga nuevas y las de SPEC-0014 ajustadas. Depende de T1 solo por el archivo de pruebas.
- [x] **T3** `app/firma/modelos.py`: `Anuncio` (estado interno), `PedidoFirma` (la aserción sin
  `vence` ni `solicitud`), `VistaAnuncio` (lo que ve la página) y `EstadoVerificacion` con
  `pagina`, `usuarios`, `anuncios` y `firmas` (P-13). Fuera `FirmaDecision` y `FirmaAprobacion`
  (sus usos se van en T7–T13). Depende de T2.
- [x] **T4** `app/firma/anuncios.py`: `Anuncios.anunciar` (idempotente con los mismos datos, `409`
  con otros, topes 500/50, `vence` acotado a 25 h 30 s, purga), `firmar` (desafío del anuncio,
  `origenes_pagina`, motivos `origen | credencial | firma | desafio | vencida`, `409` si ya está
  firmado, guarda solo usuario y credencial), `consumir` (motivos `desconocida | sin-firma |
  desafio | vencida | usada`, síncrono, el usado queda marcado hasta vencer), `firmante(id)` y
  `vista(id)` (P-03 a P-05). `verificador.py` se reduce a configuración y estado. Depende de T3.
- [x] **T5** `app/firma/registro.py`: desafíos de registro en memoria (5 min, tope 100), verificar
  con `verificar_registro` y `origenes_pagina`, y armar el bloque para `APROBADORES_CONFIG` (P-09).
  `__init__.py` con lo público. Depende de T3.
- [x] **T6** `tests/firma_util.py` gana el origen como parámetro; `test_spec0015_anuncios.py`:
  cada operación y cada motivo, topes, vencimiento y tolerancia, reuso, firma con el origen del
  dashboard → `origen`, registro feliz y con cada rechazo, nada de la aserción en el log (RF-06).
  Depende de T4 y T5.

## El broker: canal y página (H1, H3, H4)
- [x] **T7** `secretos/canal.py`: `PedidoAnuncio`, `EstadoAnuncio`, `PedidoAccion.solicitud` en vez
  de `aprobacion`; `InformeBroker.aprobacion` con el estado nuevo. Depende de T3.
- [x] **T8** `broker/servicio.py`: carga de `Anuncios` y `Registro`; `POST/GET
  /interno/v1/anuncios`; `ejecutar` consume el anuncio en las `siempre` (mismo orden que P-08 de
  SPEC-0014); `/estado` con los contadores; auditoría de anuncios rechazados (E12). Depende de T4
  y T7.
- [x] **T9** `broker/pagina.py`: la app de la página (API `/pagina/v1`, `GET /firmar`, `/registro`
  y `/assets/<nombre>` desde `dist-firma`, cabeceras de P-11, `Origin` y `Content-Type` en los POST,
  límite de 60 por minuto, errores sin el valor, auditoría de firmas y registros), y
  `broker/despacho.py` (reparte por `scope["server"][1]`, otro puerto `404`, el ciclo de vida va al
  canal). `crear_app_broker` devuelve el despacho y expone las dos apps para las pruebas
  (P-01, P-10). Depende de T5 y T8.
- [x] **T10** `arranque.py` y `broker/__main__.py`: un segundo socket con `FIRMA_PUERTO` (8002 por
  defecto), los dos en el mismo `uvicorn.Server`; el principal sigue con uno. Prueba de
  `puerto`/sockets sin red real. Depende de T9.
- [x] **T11** `test_spec0015_broker.py`, contra el broker en `ASGITransport` (canal en `:8001`,
  página en `:8002`): anuncio feliz, duplicado y cada rechazo; página con un anuncio (texto, sin
  HTML), CSP y cabeceras, `Origin` ajeno y `Content-Type` → `403`/`415`, estáticos sin rutas
  (`../`), límite; el canal en el puerto de la página y la página en el del canal → `404`;
  ejecutar sin firma, con firma de otro agente, con otros parámetros, vencida y reusada. Las de
  `test_spec0014_broker.py` que mandaban la aserción se reescriben aquí o se retiran con
  comentario. Depende de T9.

## El proceso principal (H2)
- [x] **T12** `secretos/ejecutor.py` y `remoto.py`: `anunciar`, `firmada_por`, `ejecutar(…,
  solicitud)`; el local no anuncia y responde que no hay firmas; `estado` con el bloque nuevo.
  Depende de T7.
- [x] **T13** `aprobacion/puerta.py`, `almacen.py`, `modelos.py`, `rutas.py`: `exigir` devuelve el
  id consumido (P-06); `decidir` consulta `Puerta.firmas` (`409 sin_firma`, `409 otro_firmante`,
  `503`) (P-07); fuera `desafio`, `_revisar_firma`, `claves`, `_firma`, `tomar_firma` y la firma
  en la decisión (`422` si llega). Depende de T12 (mismo cambio a lo largo del canal).
- [x] **T14** `secretos/broker.py`: anuncia al quedar `Pendiente` una solicitud que pide firma,
  sin cambiar la respuesta al agente si el anuncio falla (P-02); pasa el id al ejecutar. Depende
  de T12 y T13.
- [x] **T15** `identidad/`: fuera `passkeys.py` y sus rutas; `main.py` conecta `Puerta.firmas` y
  deja de crear `Passkeys`. `test_spec0004_sistema.py`: `identidad → {base, firma}` pasa a
  `identidad → {base}`. Depende de T13.
- [x] **T16** `db/postgres/004_firma_en_el_broker.sql` (P de Modelo de datos) y
  `test_spec0015_integracion.py`: la migración aplica sobre una base con 003, y el almacén crea,
  decide y consume sin `firma`. `test_spec0014_integracion.py` y `test_spec0014_passkeys.py`
  ajustados o retirados con comentario. Depende de T13.
- [x] **T17** `test_spec0015_flujo.py`, en los dos modos donde aplique: pendiente → anuncio →
  firma en la página → aprobar → ejecutar; aprobar sin firma y con otro firmante (`409`); broker
  caído al aprobar (`503`); broker reiniciado y reintento del agente que vuelve a anunciar; el
  mismo recorrido por MCP; **engaño en vivo** (RF-07: el principal muestra A y anuncia B, la firma
  del dashboard se rechaza, solo la de la página sobre B ejecuta B; anunciar B y ejecutar A da
  `403`). `test_spec0014_flujo.py` se reescribe o retira con comentario. Depende de T11 y T14.

## La página y el dashboard (H1, H3, H4)
- [x] **T18** `frontend/src/firma/webauthn.ts` (movido desde `src/`, con sus pruebas) y
  `src/firma/pagina.ts` (+ `.test.ts`): leer las respuestas de la página, marcar invisibles y
  cortar a 2000, armar el cuerpo de la firma y del registro, mensajes sin el valor recibido
  (P-12). Depende de los contratos (T9), no del código.
- [x] **T19** `frontend/firma.html`, `src/firma/principal.ts` (DOM con `textContent`, el id del
  fragmento, firmar y registrar), `vite.firma.config.ts` (`dist-firma`, sin polyfill en línea) y
  `npm run build` con los dos builds. Depende de T18.
- [x] **T20** Dashboard: `aprobacion.ts` (sin firma en la decisión, mensajes de `409`),
  `Aprobacion.tsx` (enlace «Revisar y firmar en el broker» con `noopener noreferrer`, aprobar sin
  passkey), `TuPasskey.tsx` (enlace a `<pagina>/registro` y si tu usuario está en el broker),
  `secretos.ts` y `Secretos.tsx` (página y contadores, E11), con sus pruebas. Depende de T12 (el
  estado) y T18 (se va `webauthn.ts` de `src/`).

## Despliegue y documentación
- [x] **T21** `Dockerfile` (copia `dist-firma`, `EXPOSE 8002`), `docker-compose.yml` y
  `red-aislada/aprobadores.yml` (publican `127.0.0.1:8002` solo en el broker),
  `config/aprobadores.ejemplo.json` con `origenes_pagina`, `.env.broker.example`; la prueba
  `test_spec0014_t21_el_ejemplo_carga` pasa al formato nuevo. Depende de T2 y T19.
- [x] **T22** `verificar.sh` sección 12 (guía de validación 4 del plan) y el CI si hace falta.
  Depende de T21.
- [x] **T23** README (aprobación verificada: registrar y firmar en la página, migrar el archivo de
  SPEC-0014), `context.md` (módulo 5, broker, dependencias), hoja de ruta y `PROGRESS.md`.
  Depende de T22.

## Validación
- [x] **T24** Las 5 capas en local: ruff, mypy (`--platform linux`), pip-audit, bandit, pytest
  completo, integración, `npm test` y los dos builds, Trivy, `verificar.sh` con y sin
  `aprobadores.yml`, gitleaks.
  Cerrada con las 5 capas del CI en verde en el PR #40; no se repitieron en local.
- [x] **T25** **Con Alex**, junto con la T24 de SPEC-0014: guía de validación 5 del plan.
  Hecha el 2026-12-10 con Windows Hello en `localhost`: aprobar sin firmar se rechaza; la página
  mostró agente, `DELETE api.github.com` y los parámetros; firmada sin aprobar, el reintento dio
  `403`; aprobada, salió una vez (`401` de GitHub con un token falso, a propósito) y el log del
  broker registró al aprobador. El `iframe` se comprobó por cabeceras (`frame-ancestors 'none'` y
  `X-Frame-Options: DENY`), no cargando uno. De paso, un `APROBADORES_CONFIG` mal armado (solo el
  bloque de la passkey) negó toda `siempre`.

## Análisis
- **Ruta crítica:** T1 → T2 → T3 → T4 → T7 → T8 → T9 → T11 → T17 → T21 → T22 → T24 → T25.
- **En paralelo:** T5 con T4; T12–T13 apenas esté T7; T18–T19 con todo el backend (dependen
  solo de los contratos del plan); T16 con T14.
- **Mismo archivo, en secuencia:** `secretos/canal.py` solo T7; `broker/servicio.py` T8 antes de
  T9; `aprobacion/puerta.py` solo T13; `main.py` solo T15; `tests/firma_util.py` en T6 y luego
  solo lectura.
- **Ajuste al implementar (T3):** `FirmaDecision`, `FirmaAprobacion`, `Verificador.verificar` y
  `EstadoVerificacion.origenes` se quedan hasta la tarea que quita su último uso (T8–T13), así la
  suite completa corre entre tareas. `CredencialConfig` suma un `nombre` opcional: el que la
  persona le dio al registrarla en la página.
- **Ajuste al implementar (T7–T11):**
  - `PedidoAccion.aprobacion` se queda, ignorada por el broker, hasta que `remoto.py` deja de
    mandarla (T12).
  - `crear_app_broker` devuelve el `Despacho`, así que las pruebas hablan con el canal con el
    puerto en la URL (`broker_util.URL_BROKER`, `:8001`).
  - Anunciar no usa el límite de acciones del broker (no toca ninguna credencial); lo acotan los
    topes de `Anuncios`.
  - Los tres recorridos de punta a punta de SPEC-0014 que firman en el dashboard quedan como
    `xfail` estricto en modo aparte: los reescribe T17 y el de passkeys se retira en T16.
  - La prueba de latencia pasa a `test_spec0015_broker.py` (firmar y consumir).
- **Ajuste al implementar (T12–T17):**
  - `Puerta.firmas` devuelve `(conocida, firmante)`: el `409 sin_firma` dice si falta la firma o si
    el broker no conoce la solicitud (se reinició: el reintento del agente la vuelve a anunciar).
    Aprobar revisa primero que la solicitud siga pendiente, así una ya decidida no consulta al
    broker.
  - `GET /secretos/estado` pide el informe del broker sin caché: los contadores de E11 cambian a
    cada rato. La caché de 30 s sigue para lo que se consulta en cada acción.
  - `tests/broker_util` deja el broker aparte en `app.state.broker_aparte`: las pruebas firman en
    su página como lo haría la persona.
  - Retirados con comentario: `test_spec0014_passkeys.py` y su doble, las pruebas de
    `Verificador.verificar` (sus casos están en `test_spec0015_anuncios.py`, que suma los tres
    algoritmos, la bandera UV sola y `crossOrigin: false`) y, de `test_spec0014_flujo.py`, el
    desafío y la firma en el dashboard (los recorridos pasan a `test_spec0015_flujo.py`).
  - Hasta T20 el dashboard sigue llamando a `/desafio` y a `/identidad/passkeys`, que ya no
    existen: en modo aparte no puede aprobar una `siempre` entre este cambio y T20.
- **Ajuste al implementar (T18–T20):**
  - `webauthn.ts` se movió a `src/firma/` y quedó solo con lo que usa la página: el registro
    manda la clave en base64url (contrato de `PedidoRegistro`) y la firma ya no lleva `vence`.
    Sus pruebas del dashboard (desafío, `firma` en la decisión, lista y baja de passkeys) se
    retiraron con esas rutas.
  - El bloque `aprobacion` del informe (`EstadoVerificacion`, `leerVerificacion`) pasó a
    `secretos.ts`: es parte del estado del broker. El enlace a la página solo se arma si el origen
    informado es https o `http://localhost` (el mismo patrón de `origenes_pagina`).
  - La página marca también los espacios que no son el común (`U+00A0`, `U+3000`) y las
    etiquetas Unicode; el salto de línea y el tabulador se muestran tal cual.
  - El HTML de la página sale con `Cache-Control: no-cache`: al probarla en Chrome, un
    `firma.html` viejo en caché pedía un JS que ya no existía y la página quedaba en blanco tras
    reconstruir. Los assets llevan hash y pueden quedar en caché.
  - Revisada en Chrome con un anuncio de prueba (sin firmar): texto plano, `⟨U+200B⟩`, corte a
    2000 con aviso, solicitud desconocida, registro con usuario inválido y sin avisos de la CSP.
- **(Plan original) El árbol no compila entre T3 y T15:** quitar `FirmaDecision`/`FirmaAprobacion` rompe a
  `canal`, `remoto`, `puerta`, `rutas` e `identidad` hasta que cada uno se ajusta. Se implementan
  seguidas y se corre la suite completa al cerrar T15; las pruebas de cada tarea corren por
  archivo mientras tanto.
- **Tareas grandes:** T4 (anuncios), T9 (página) y T13 (puerta) son las mayores; cada una es un
  solo cambio coherente y partirlas dejaría estados a medias sin probar.
- **Omisiones revisadas:**
  - `si_contaminada` y `nunca` no cambian (no anuncian ni piden firma);
  - el egreso web no pasa por el broker;
  - el aviso por webhook sigue igual: su acción es `nunca`;
  - el modo integrado no anuncia: no hay otro proceso que muestre la página.
- **Bloqueo posible:** WebAuthn en la página exige contexto seguro y que su origen calce con el
  `rp_id`: la validación manual usa `http://localhost:8002`, no `127.0.0.1`.
- **Ajuste al implementar (T21–T23):**
  - `.dockerignore` es una lista de permitidos: sin `!frontend/firma.html` y
    `!frontend/vite.firma.config.ts` la imagen no construía la página. `dist-firma` local se ignora
    como `dist`.
  - La capa `imagen` del CI comprueba además que la imagen traiga `srv/frontend/dist-firma/firma.html`.
  - `verificar.sh` 12e–12h: anunciar y ejecutar sin firmar da `403` (`sin-firma`); la página se
    publica solo en `127.0.0.1`, con `frame-ancestors 'none'` y `X-Frame-Options: DENY`; el canal
    no responde en el puerto de la página (`404`) ni se publica; el agente no alcanza
    `broker:8002`. Corrido en local con `aprobadores.yml`: todo en verde.
  - README: el registro y la firma en la página, y cómo pasar un archivo de SPEC-0014
    (`origenes` → `origenes_pagina`).
