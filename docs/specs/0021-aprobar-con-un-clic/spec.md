# SPEC-0021 — Aprobar con un clic desde la notificación

> Estado: **aprobada** (2026-12-11, D-01 = A) · Autor: Alex · Fecha: 2026-12-11
> [Hoja de ruta](../hoja-de-ruta.md), «Para más adelante». Retoma lo que
> [SPEC-0006](../0006-human-in-the-loop/spec.md) dejó fuera (D-03): aprobar desde el canal del aviso.
> Se abrió como 0018 en una rama que no se subió a tiempo; se renumeró a 0021 el 2026-12-14, porque
> en `main` la 0018 es [la segunda opinión más rápida](../0018-opinion-rapida/spec.md).

## Objetivo
Que quien recibe el aviso de una solicitud llegue **con un clic a esa solicitud, lista para
decidir**, en vez de abrir el dashboard y buscarla.

Hoy el aviso (E13 de SPEC-0006) dice «apruébala o niégala en `/modulos/aprobacion`» y nombra la
solicitud por los 8 primeros caracteres de su id. Con varias pendientes hay que cotejar ese prefijo a
mano. El enlace quita esa fricción sin cambiar **quién decide ni cómo**.

### Qué hace y qué no
- **Sí:** el aviso lleva un enlace a `/modulos/aprobacion` con esa solicitud resaltada y abierta. Si
  la persona no tiene sesión, entra y llega ahí.
- **No decide nada.** Abrir el enlace no aprueba ni niega. La decisión sigue siendo un botón en el
  dashboard, de una persona `aprobador` con sesión (SPEC-0009), tras ver los parámetros reales; y
  las acciones `siempre` con passkey siguen pidiendo la firma en la página del broker
  (SPEC-0014 y 0015).

## Historias de usuario

### H1 (P1) — Del aviso a la solicitud
Como aprobador, quiero que el aviso traiga un enlace que me lleve a la solicitud, para decidir sin
buscarla.

- **E1.** Con `url_dashboard` configurada, el aviso termina con
  `<url_dashboard>/modulos/aprobacion?solicitud=<prefijo>`, donde `<prefijo>` son los mismos 8
  caracteres que el aviso ya muestra. El resto del aviso no cambia (E13: nunca parámetros).
- **E2.** Sin sesión, el enlace muestra el ingreso en esa misma dirección y, tras entrar, la persona
  ve la solicitud (no la página de inicio).
- **E3.** Con sesión, la pantalla de aprobación desplaza hasta la solicitud pendiente cuyo id empieza
  con ese prefijo y la resalta. Si hay más de una, ninguna se resalta y se avisa.
- **E4.** Si la solicitud ya no está pendiente (decidida, vencida, usada o cancelada), la pantalla lo
  dice con su estado y quién decidió, en vez de «no existe». Solo cuenta lo que la bandeja ya
  muestra (las 50 últimas decididas): una más antigua se trata como desconocida (E5).
- **E5.** Un prefijo que no corresponde a ninguna solicitud, o con otra forma, se ignora con un aviso
  breve. Nunca se refleja el valor recibido.

### H2 (P2) — El aviso sigue siendo seguro para el canal
Como responsable del despliegue, quiero que el enlace no abra nada nuevo en el canal del aviso.

- **E6.** El enlace lleva solo el prefijo: ni el id completo, ni parámetros, ni ningún token. Quien
  lea el canal (o un servicio que despliegue la vista previa del enlace) no obtiene nada que le sirva:
  la página sin sesión solo muestra el ingreso, y la API sigue exigiendo cookie y `X-AgentGuard-CSRF`.

## Casos borde
- **Vista previa del enlace** (Slack y similares hacen un `GET`): devuelve la misma página de
  siempre, sin datos y sin efectos.
- **Enlace reenviado** a alguien sin cuenta: ve el ingreso. A un `lector`: ve la solicitud sin los
  botones, como hoy.
- **Dos pendientes con el mismo prefijo** (muy improbable con ids aleatorios): ver E3.
- **Dirección pública distinta** de la que usa el navegador (proxy inverso): manda `url_dashboard`;
  si está mal, el enlace no abre, pero nada se ejecuta.
- **El aviso falla o `url_dashboard` falta:** el aviso sale como hoy, sin enlace (E13).

## Requisitos funcionales
- **RF-01.** `APROBACION_CONFIG` acepta `url_dashboard` (opcional): `https://host[:puerto][/ruta]` sin
  consulta ni fragmento; `http` solo para `localhost`, una IP privada o un nombre sin puntos. Una
  inválida deja la configuración inválida, como el resto de sus claves.
- **RF-02.** El enlace usa solo el prefijo de 8 caracteres (`^[A-Za-z0-9_-]{8}$`), nunca el id completo.
- **RF-03.** Abrir el enlace no cambia el estado de ninguna solicitud: no hay ruta nueva en la API y
  `decidir` no cambia (cookie, CSRF, rol `aprobador`, firma en el broker).
- **RF-04.** El frontend valida el parámetro con ese patrón antes de usarlo y no lo escribe en el
  documento como HTML.
- **RF-05.** `/aprobacion/estado` informa si el enlace está activo, para que la pantalla lo muestre.

## Criterios de éxito
- **CE-1.** Una prueba de la puerta: con `url_dashboard`, el aviso trae el enlace con el prefijo y
  nada más; sin ella, el aviso es idéntico al de hoy.
- **CE-2.** Pruebas del frontend (lógica pura, sin DOM) de E2–E5: leer el prefijo, buscar la
  solicitud, y el mensaje para decidida, vencida, ambigua e inválida.
- **CE-3.** Sin cambios en los criterios de seguridad de SPEC-0006, SPEC-0009, SPEC-0014 y SPEC-0015:
  sus pruebas pasan sin tocarlas.
- **CE-4.** Las 5 capas en verde, y una comprobación a mano abriendo el enlace en el stack local (con
  sesión, sin sesión, decidida e inválida). El envío al webhook lo cubren las pruebas con doble.

## Supuestos
- El aviso sigue siendo una acción del broker sin parámetros salvo `texto` (SPEC-0006 E13).
- Quien aprueba abre el enlace desde un navegador que alcanza el dashboard. La página de firma del
  broker sigue publicada solo en `127.0.0.1` (SPEC-0015): para una acción `siempre` con passkey, el
  dashboard ya explica que se firma ahí.
- El ingreso se muestra en la misma dirección sin redirigir (hoy lo hace `App.tsx`); el plan lo
  comprueba.

## Fuera de alcance
- **Aprobar o negar desde el enlace o con botones dentro del canal** (D-01).
- Enlaces con token firmado, de un solo uso, o que reemplacen el ingreso.
- Publicar la página de firma del broker fuera de `127.0.0.1`.
- Cambiar el contenido del aviso con parámetros o con el resumen del modelo (SPEC-0013 D-02).

## Decisión

### D-01 — ¿Hasta dónde llega «un clic»? **Resuelta: A** (Alex, 2026-12-11)
- **A. (elegida) Un clic lleva a la solicitud; decidir es otro clic, en el dashboard.** Es lo de
  esta spec. La persona ve los parámetros reales antes de decidir, y nada de lo que circula por el
  canal sirve para aprobar.
- **B. Un clic aprueba o niega desde el propio enlace** (callback firmado). Es lo que la hoja de ruta
  llamaba «aprobar con un clic», pero obliga a que **el enlace sea una credencial de aprobación**:
  quien lo reciba o reenvíe, o cualquier vista previa que haga un `POST`, decide sin ver los
  parámetros, y no hay forma de saber qué persona lo pulsó (SPEC-0009 registra quién decide).
  Tampoco puede reemplazar la firma de las acciones `siempre` (SPEC-0014 y 0015). Si se quiere,
  sería una spec aparte, solo para negar (la dirección segura), con confirmación en una página.
