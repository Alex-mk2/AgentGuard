# SPEC-0015 — Lo que se firma, visto fuera del frontend

> Estado: **borrador** (preguntas abiertas P-1 a P-3) · Autor: Alex · Fecha: 2026-12-07
> [Hoja de ruta](../hoja-de-ruta.md), «Para más adelante». Cierra el riesgo residual que
> [SPEC-0014](../0014-aprobacion-broker/spec.md) aceptó en «Qué protege y qué no»: el engaño en vivo.

## Objetivo
Con SPEC-0014, el broker ejecuta una acción `aprobacion: siempre` solo con la firma (passkey) de
un aprobador que él conoce. Pero la persona firma en el dashboard, y el dashboard lo sirve el
proceso principal. Si ese proceso está comprometido, puede mostrarle la acción **A** (crear un
issue en `web`) y pedirle la firma sobre la acción **B** (borrar el repo `produccion`). La persona
no tiene cómo notarlo: el desafío que firma es un hash opaco.

Esta spec mueve **lo que la persona mira y firma** a una página que sirve el broker, en su propio
origen. El broker muestra la acción tal como **él** la va a ejecutar (validada con su propia
configuración) y solo acepta firmas hechas en esa página: el navegador escribe el origen en cada
firma WebAuthn, y un proceso principal comprometido no puede firmar con el origen del broker.

### Qué protege y qué no
- **Protege contra el engaño en vivo.** Lo que se ve en la página del broker es exactamente lo que
  el broker ejecutará. Una firma hecha en cualquier otra página (el dashboard incluido) no vale.
- **Protege contra un bloque de passkey falso** (P-3). Si el dashboard comprometido muestra la
  clave pública del atacante como «tu bloque», el operador la copiaría al broker. Registrada en la
  página del broker, el bloque lo calcula el broker.
- **No protege contra una persona que no lee.** Si el agente comprometido pide algo dañino y la
  persona lo firma sin mirar, se ejecuta. Queda su usuario en el log del broker.
- **No protege contra un broker comprometido.** El broker ya tiene las credenciales: si cae, todo
  cae (igual que hoy).
- **No cambia `si_contaminada` ni `nunca`** (SPEC-0014 D-02).

## Historias de usuario

### H1 (P1) — Veo lo que firmo donde el proceso principal no llega
Como aprobador, quiero revisar y firmar la acción en una página del broker, para que un proceso
principal comprometido no pueda mostrarme una cosa y hacerme firmar otra.

- **E1.** Al crear una solicitud que pide firma (SPEC-0014 P-05), el proceso principal se la
  anuncia al broker: id, agente, acción y parámetros. El broker valida los parámetros con **su**
  `SECRETOS_CONFIG` y guarda el anuncio en memoria hasta que vence. Un anuncio inválido no se
  guarda y la solicitud no se podrá firmar.
- **E2.** La solicitud pendiente en el dashboard ofrece **«Revisar y firmar en el broker»**, un
  enlace a la página del broker para esa solicitud.
- **E3.** La página del broker muestra, como texto plano y nunca como HTML: el agente, la acción y
  su descripción, el método y el host de destino, cada parámetro con su valor, y cuándo vence. Son
  los datos del anuncio que el broker validó, no los del dashboard.
- **E4.** Al firmar, el navegador pide la passkey. El broker verifica la firma (como en SPEC-0014
  E2) y además que su origen sea el de la página del broker. Si verifica, guarda la firma con el
  usuario del aprobador.
- **E5.** Una firma hecha en otro origen, el dashboard incluido, da `403` en el broker aunque la
  passkey y el desafío sean correctos.

### H2 (P1) — Aprobar sigue siendo un solo recorrido
Como aprobador, quiero que el dashboard registre mi decisión en cuanto firmo, sin copiar nada.

- **E6.** Tras firmar en el broker, la persona aprueba en el dashboard. El proceso principal le
  pregunta al broker si esa solicitud está firmada y por quién. La aprueba solo si está firmada y si
  quien firmó es la misma persona con sesión en el dashboard. Si no, responde `409` y dice por qué.
- **E7.** Negar no pide firma y sigue en el dashboard, como hoy.
- **E8.** Al ejecutar, el proceso principal manda solo el id de la solicitud. El broker usa la
  firma que él guardó y verifica que el agente y la huella de los parámetros recibidos sean los
  firmados, que no venció y que no se usó. Si no hay firma guardada, `403` (`sin-firma`).

### H3 (P1) — Mi passkey la registro en el broker
Como aprobador, quiero registrar mi passkey en la página del broker, para que el bloque que copia
el operador lo haya calculado el broker y no el proceso principal (P-3).

- **E9.** La página del broker ofrece «Registrar mi passkey»: crea la credencial, verifica el
  registro con su propio origen y muestra el bloque para `APROBADORES_CONFIG`. No lo escribe: el
  archivo sigue siendo de solo lectura y vale al reiniciar (SPEC-0014 E6).
- **E10.** La sección «Tu passkey de aprobación» del dashboard pasa a ser un enlace a esa página y
  el estado de tus passkeys en el broker. El dashboard ya no guarda passkeys.

### H4 (P2) — Se ve qué página firma
- **E11.** `/estado` del broker y la pantalla del Secret Broker informan la dirección de la página
  de firma y cuántos anuncios y firmas tiene vigentes. Nunca firmas ni parámetros.
- **E12.** El log de auditoría del broker registra cada anuncio rechazado, cada firma aceptada (con
  su usuario) y cada firma rechazada (con el motivo, por ejemplo `origen`).

## Casos borde
- **El broker se reinicia:** pierde anuncios y firmas. Si la persona abre el enlace, la página
  dice que el broker no conoce la solicitud, y el proceso principal la vuelve a anunciar al pedir
  el enlace. Una firma todavía no usada se pierde y hay que volver a firmar.
- **El mismo id anunciado dos veces:** con los mismos datos no cambia nada. Con datos distintos se
  rechaza (`409`) y se conserva el primero.
- **Muchos anuncios** (un principal comprometido inunda el broker): hay un tope global y por
  agente. Pasado el tope, `429` y no se guarda.
- **Firmó, pero el dashboard niega:** la firma no se usa y vence.
- **Firma alguien distinto de quien aprueba en el dashboard:** `409` en el dashboard (E6).
- **El enlace del dashboard lleva a una página falsa** que imita al broker: las firmas que obtenga
  tienen otro origen y el broker las rechaza (E5). La persona reconoce la página del broker por su
  dirección.
- **El enlace lleva a la página real, pero de otra solicitud:** la página muestra honestamente esa
  otra acción. Es el caso de la persona que no lee.
- **La solicitud vence o se cancela en el dashboard:** el broker no se entera hasta que vence su
  anuncio. Una firma de una solicitud cancelada no sirve, porque el boleto del proceso principal ya
  no existe (SPEC-0014 E10: hacen falta los dos).
- **Parámetros grandes o con caracteres de control:** la página los muestra como texto, con
  caracteres invisibles marcados, y corta lo que pase de un tope con un aviso.
- **La página dentro de un `iframe`** del dashboard u otro sitio: no se carga (contra el
  *clickjacking*).
- **Navegador sin WebAuthn o la página sin contexto seguro:** la página lo dice; la solicitud sigue
  pendiente.

## Requisitos funcionales
- **RF-01.** La página de firma la sirve el broker en un **puerto propio**, separado del canal
  interno (que sigue con token y sin publicarse). Ese puerto no acepta las rutas del canal interno,
  y el canal interno no acepta las de la página.
- **RF-02.** La página no ejecuta nada que venga del proceso principal: su HTML, su JS y su CSS
  son archivos del broker, con una CSP estricta (`default-src 'self'`, `frame-ancestors 'none'`).
  Los datos del anuncio se insertan como texto.
- **RF-03.** El broker acepta solo firmas cuyo `clientDataJSON.origin` sea uno de los orígenes de
  la página de firma en `APROBADORES_CONFIG`. Los orígenes del dashboard dejan de valer para firmar
  acciones.
- **RF-04.** Anuncios y firmas viven en memoria del broker (sin base, SPEC-0014 D-03), con tope y
  vencimiento.
- **RF-05.** Ver la página de una solicitud exige conocer su id (aleatorio, ≥ 128 bits). No hay
  una lista de pendientes en la página.
- **RF-06.** Ninguna respuesta ni log trae la firma, el `authenticatorData` ni el `clientDataJSON`.
  Los errores de la página no reflejan lo recibido.
- **RF-07.** Las pruebas unitarias firman con claves generadas en la prueba y simulan el origen,
  con un caso de engaño en vivo: el dashboard muestra A, el anuncio es B y la firma del dashboard
  se rechaza.

## Criterios de éxito
- En las pruebas, una firma hecha con el origen del dashboard da `403` en el 100 % de los casos,
  aunque la passkey y el desafío sean válidos.
- En la prueba de engaño en vivo, la página del broker muestra los parámetros de B y la acción solo
  se ejecuta con una firma sobre B hecha en la página del broker.
- `verificar.sh` comprueba en la red aislada que el agente no alcanza la página de firma, que `app`
  no alcanza ni resuelve su puerto, y que el canal interno no se publica en el host.
- Flujo manual con Windows Hello en la red aislada: registrar en el broker, copiar el bloque,
  reiniciar, firmar en el broker y aprobar en el dashboard (prueba con Alex).
- Las 5 capas en verde.

## Supuestos
- La persona abre la página de firma en el mismo equipo que el dashboard, por `localhost` o por
  HTTPS. Por defecto se publica en `127.0.0.1`; para aprobadores remotos va detrás de un proxy con
  HTTPS (fuera de alcance).
- El broker sigue con un solo worker.
- Los aprobadores son los mismos usuarios del dashboard (SPEC-0009), como en SPEC-0014.

## Fuera de alcance
- Mostrar lo que se firma en el propio autenticador (no lo soportan los navegadores) o en un
  segundo dispositivo.
- Negar desde la página del broker.
- Aprobación de a dos.
- Publicar la página con HTTPS y certificados propios.
- Recargar `APROBADORES_CONFIG` sin reiniciar el broker.

## Decisiones
- **D-01 — Lo que se firma lo muestra la página del broker, y el broker solo acepta su origen.** El
  origen lo pone el navegador en cada firma: un proceso principal comprometido puede mostrar lo que
  quiera en su página, pero no puede obtener una firma con el origen del broker. Se descartaron:
  - *mostrarlo en el autenticador* (la extensión `txAuthSimple` de WebAuthn): ningún navegador la
    soporta;
  - *calcular el desafío en el navegador:* el JS lo sirve el mismo proceso comprometido;
  - *un segundo dispositivo* (una app en el teléfono): resuelve lo mismo con mucho más alcance.

  SPEC-0014 D-01 descartó esta página porque suma una superficie para personas al broker. Aquí se
  acepta con condiciones: un puerto aparte, sin el canal interno, una CSP estricta y solo tres cosas
  (ver una solicitud, firmarla y registrar una passkey). El broker ya trata como hostil lo que le
  manda el proceso principal; la página suma el navegador de la persona como origen.
- **D-02 — Anuncio en vez de firma transportada.** El broker guarda el anuncio y la firma él mismo,
  y el proceso principal solo manda el id al ejecutar. Así lo que se muestra, lo que se firma y lo
  que se ejecuta salen de un mismo registro del broker. El proceso principal deja de guardar y
  entregar la firma (`aprobaciones.firma`, `tomar_firma` de SPEC-0014).

## Preguntas abiertas
- **P-1. ¿La página la sirve el broker o un contenedor aparte?** Propuesta: **el broker, en un
  puerto propio** (RF-01). Un solo proceso de confianza, y el broker ya recibe entrada hostil.
  Alternativa: un tercer contenedor `firmador`, sin credenciales, que muestra y releva al broker.
  Mantiene al broker sin rutas para personas, pero suma un servicio, un token y una red. Si se
  compromete, puede engañar igual que hoy el dashboard: no gana nada frente a un broker bien
  acotado.
- **P-2. ¿La firma en el dashboard de SPEC-0014 se quita o convive?** Propuesta: **se quita**. Con
  la página activa, el broker rechaza el origen del dashboard (RF-03); dejar los dos modos dejaría
  abierto el camino que esta spec cierra. Si no hay orígenes de página en `APROBADORES_CONFIG`, la
  configuración es inválida y el broker niega toda acción `siempre` (falla cerrado).
- **P-3. ¿El registro de passkeys pasa a la página del broker?** Propuesta: **sí** (H3). Cierra el
  bloque falso, y el dashboard deja de guardar passkeys (E10): la tabla `passkeys` de SPEC-0014 se
  retira en una migración nueva. Alternativa: dejar el registro en el dashboard y que el operador
  verifique el bloque por otro medio. Es más simple, pero deja el hueco.
