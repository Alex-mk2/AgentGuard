# SPEC-0016 — Canal cifrado y autenticado entre `app` y el broker

> Estado: **aprobada** (2026-12-10) · Autor: Alex · Fecha: 2026-12-08
> [Hoja de ruta](../hoja-de-ruta.md), «Para más adelante». Cierra la puerta que
> [SPEC-0010](../0010-broker-aparte/spec.md) D-03 dejó abierta: la URL del broker ya acepta
> `https://`, pero nada arma ni gestiona los certificados.

## Objetivo
Hoy `app` le habla al broker por HTTP en claro, dentro de una red `internal` de Docker. En cada
petición viaja el token de servicio (`AGENTGUARD_BROKER_TOKEN`). Viajan también los parámetros de
las acciones, las respuestas de terceros y, desde SPEC-0011 y SPEC-0015, los textos que se cotejan
con los secretos, además de los anuncios y las firmas. Eso se sostiene porque los dos contenedores
comparten una red que nadie más ve. Si el broker vive en otra máquina, o si alguien más entra a esa
red, todo eso se puede leer y el token se puede reusar.

Esta spec pone **TLS mutuo** en el canal: el broker prueba quién es con un certificado y `app`
también, ambos emitidos por una CA propia de AgentGuard. Así el token ya no viaja en claro, una
conexión sin certificado no llega ni a pedir el token, y el broker puede vivir fuera de la máquina
de `app`. Incluye cómo se emiten los certificados y cómo se rotan sin cortar el servicio.

### Qué protege y qué no
- **Protege contra quien escucha la red** entre `app` y el broker: no ve el token, los parámetros
  ni las respuestas.
- **Protege contra un broker falso.** `app` solo habla con quien presente un certificado de
  servidor de la CA del canal con el nombre esperado. Un impostor no recibe ni el token ni las
  acciones.
- **Protege contra un cliente que robó solo el token.** Sin el certificado de cliente de `app`, el
  broker corta la conexión antes de leer la petición.
- **No protege contra un `app` comprometido.** Tiene su certificado y su token; es el mismo riesgo
  residual de SPEC-0010, que acotan SPEC-0014 y SPEC-0015.
- **No protege contra el robo de la clave de la CA.** Quien la tenga emite certificados válidos.
  Por eso la clave de la CA no se monta en ningún contenedor (E3).

## Historias de usuario

### H1 (P1) — El canal va cifrado y los dos lados se autentican
Como operador, quiero que `app` y el broker se hablen por TLS mutuo, para que nadie en la red lea
el token ni se haga pasar por uno de los dos.

- **E1.** Con `SECRETOS_BROKER_URL` en `https://`, `app` exige al broker un certificado firmado por
  la CA del canal (`SECRETOS_BROKER_CA`), con el nombre del host de la URL. También presenta el
  suyo (`SECRETOS_BROKER_CERT` y `SECRETOS_BROKER_CLAVE`). Si el broker no presenta un certificado
  válido, la acción responde `503`, como cuando el broker no contesta (`CanalCaido`), y nunca cae a
  HTTP.
- **E2.** Con TLS configurado (`BROKER_TLS_CERT`, `BROKER_TLS_CLAVE` y `BROKER_TLS_CA_CLIENTES`),
  el broker sirve el canal solo por TLS y exige un certificado de cliente de esa CA con uso
  `clientAuth`. Una conexión sin certificado, con uno de otra CA, vencido o sin `clientAuth` se
  corta en el handshake. El token de servicio **se sigue exigiendo** encima: son dos llaves
  distintas.
- **E3.** La clave privada de la CA nunca se monta en `app` ni en el broker. Cada uno recibe solo
  el certificado de la CA, su propio certificado y su propia clave.

### H2 (P1) — Emitir los certificados sin ser experto en PKI
Como operador, quiero un comando que arme la CA y los certificados del canal, para no improvisar
con `openssl`.

- **E4.** Un comando de la imagen emite:
  - una CA (clave EC P-256, 5 años, `pathlen:0`);
  - un certificado de servidor para el broker, con los nombres DNS e IP que se le indiquen, uso
    `serverAuth`, 90 días por defecto;
  - un certificado de cliente para `app`, uso `clientAuth`, 90 días por defecto.

  Escribe cada clave con permisos `0600` y nunca imprime una clave.
- **E5.** Sirven también certificados de una CA externa (la PKI de Vault u OpenBao, step-ca, la
  corporativa) en PEM: AgentGuard no depende de su propio comando.
- **E6.** `despliegue/red-aislada/` y el compose de ejemplo traen el canal con TLS mutuo. Los
  certificados van como *secrets* de compose, nunca en la imagen ni versionados. `verificar.sh`
  comprueba que el canal ya no acepta HTTP, que rechaza un cliente sin certificado y que acepta a
  `app`.

### H3 (P2) — Rotar los certificados sin reiniciar
Como operador, quiero cambiar los certificados que vencen sin cortar el servicio ni perder los
anuncios y firmas, que el broker guarda en memoria (SPEC-0015).

- **E7.** `app` y el broker releen sus archivos de certificado y clave cuando cambian, como mucho
  60 s después. Las conexiones nuevas usan el certificado nuevo y las abiertas terminan con el
  anterior. Un archivo nuevo inválido (no parsea, la clave no calza o ya venció) no reemplaza al
  vigente: queda el anterior y el error va al log y a `/estado`.
- **E8.** El estado del broker en el dashboard (`/modulos/secretos`) muestra:
  - si el canal va con TLS mutuo o en claro;
  - cuándo vence cada certificado del canal (el de `app`, el del broker y el de la CA);
  - un aviso desde 14 días antes del vencimiento, y un error si ya venció.

  Nunca muestra rutas, claves ni números de serie.

### H4 (P1) — HTTP en claro solo donde se puede ver
Como operador, quiero que AgentGuard no acepte un canal en claro hacia otra máquina.

- **E9.** `SECRETOS_BROKER_URL` en `http://` vale solo hacia `localhost` o un nombre sin puntos
  (el nombre de un servicio de compose en una red interna, como hoy). Con cualquier otro host (un
  FQDN o una IP que no sea de loopback), `app` lo trata como URL inválida: arranca, pero las
  acciones dan `503` y el motivo va al log y a `/estado`, como cualquier configuración inválida
  del broker.
- **E10.** Mientras el canal vaya en claro, `/estado` y la pantalla del broker muestran un aviso
  permanente, igual que el modo integrado.

## Casos borde
- **TLS a medias.** Si `app` tiene `https` pero le faltan el cert o la clave de cliente, o si el
  broker tiene la CA de clientes pero no su certificado, la configuración es inválida y falla
  cerrado. `app` responde `503` con el motivo en `/estado`. El broker no arranca el canal: sale con
  un mensaje que nombra la variable, no la ruta.
- **Cert de `app` usado como servidor, o al revés.** Se rechaza: el uso extendido (`serverAuth` o
  `clientAuth`) se comprueba en los dos lados.
- **Nombre que no calza.** Si el certificado del broker no incluye el host de la URL, se rechaza,
  aunque sea de la CA correcta.
- **Reloj desfasado.** Un certificado fuera de su vigencia se rechaza. El aviso de E8 usa el reloj
  de cada proceso.
- **La página de firma (8002).** No usa el certificado del canal ni pide certificado de cliente: la
  usa un navegador. Su TLS lo define D-03.
- **El healthcheck de la imagen.** Hoy pide `http://localhost:$PORT` dentro del broker. Con TLS
  tiene que seguir funcionando sin certificado de cliente y sin abrir el canal a nadie más.
- **El modo integrado** (sin `SECRETOS_BROKER_URL`) no cambia: no hay canal.
- **Errores.** Ningún error, log ni `/estado` lleva rutas de archivo, el contenido de un PEM, una
  clave ni el token: nombran la variable y el motivo.

## Requisitos funcionales
- **RF-01.** Con TLS configurado, el broker no acepta conexiones al canal sin un certificado de
  cliente válido de la CA configurada, con `clientAuth`. Mínimo TLS 1.2.
- **RF-02.** Con URL `https`, `app` verifica el certificado del broker contra
  `SECRETOS_BROKER_CA` (no contra las CA del sistema) y el nombre del host. Nunca desactiva la
  verificación y nunca cae a HTTP.
- **RF-03.** El token de servicio se sigue exigiendo con TLS. Un certificado válido sin token da
  `401`, igual que hoy.
- **RF-04.** Las claves privadas se leen de archivos. No se aceptan en variables de entorno, no se
  copian a la imagen, no se registran en el log y no se devuelven en ninguna respuesta.
- **RF-05.** El comando de E4 emite la CA, el certificado de servidor y el de cliente, con los usos,
  vigencias y permisos de E4. Rechaza nombres inválidos sin reflejar el valor.
- **RF-06.** La rotación (E7) toma un par cert+clave nuevo y válido en 60 s como máximo, sin
  reiniciar, y nunca deja el canal sin certificado.
- **RF-07.** `/estado` del broker y de `app` informan del canal: `tls_mutuo` o `en_claro`, las
  fechas de vencimiento y los avisos de E8 y E10.
- **RF-08.** `http://` hacia un host que no sea `localhost` ni un nombre sin puntos es una URL
  inválida (E9).
- **RF-09.** El compose de la red aislada y el de ejemplo usan TLS mutuo. `verificar.sh` lo
  comprueba (E6) y el CI lo corre en la capa `imagen`.

## Criterios de éxito
- **CE-1.** En la red aislada, una captura del tráfico entre `app` y el broker no muestra el token
  ni ningún parámetro (lo comprueba `verificar.sh` con un cliente sin certificado y con `http://`,
  y la suite con un servidor de prueba).
- **CE-2.** Un cliente con el token correcto y sin certificado no obtiene ninguna respuesta HTTP del
  canal.
- **CE-3.** Rotar el certificado del broker con el stack corriendo no hace fallar ninguna acción en
  curso. Los anuncios y firmas de SPEC-0015 siguen ahí después.
- **CE-4.** La latencia p50 de una acción vía broker sube menos de 5 ms con TLS mutuo (conexiones
  reusadas; el criterio de SPEC-0010 era < 20 ms en total).
- **CE-5.** Las 5 capas en verde, con pruebas `test_spec0016_*` para E1–E10 y los casos borde.

## Supuestos
- `cryptography` ya está en la imagen (SPEC-0014); no se agregan dependencias nuevas.
- uvicorn y httpx soportan TLS mutuo con un `ssl.SSLContext` propio. Rotar sin reiniciar es volver
  a cargar el par en el mismo contexto: las conexiones nuevas lo usan.
- La CA propia vive fuera de los contenedores: la guarda el operador, igual que hoy guarda
  `.env.broker`.
- Sigue habiendo un solo `app` y un solo broker. Varios brokers con balanceo quedan fuera.

## Fuera de alcance
- Credenciales dinámicas, otro gestor de secretos y CD: siguen en la hoja de ruta.
- Revocación (CRL u OCSP). Con certificados de 90 días, revocar es rotar y retirar el viejo de la
  CA de confianza; se documenta.
- TLS para Postgres, Vault u OpenBao y el modelo local: el de Vault ya existe (SPEC-0011); el resto
  va en su propia spec si hace falta.

## Decisiones
Las tres preguntas abiertas se resolvieron con la propuesta (Alex, 2026-12-10).

- **D-01. TLS mutuo más el token de servicio.** Con solo TLS no habría certificado de cliente que
  emitir ni rotar, pero quien robe el token llegaría al canal. Son dos llaves que se roban por
  caminos distintos, y el costo extra es un certificado más en el mismo comando.
- **D-02. Un comando propio emite los certificados**, y se acepta cualquier PEM externo (E5). Se
  descartó dejar solo documentación con `openssl` o step-ca, y depender de la PKI de Vault u
  OpenBao.
- **D-03. HTTPS opcional en la página de firma (8002)**, con certificado propio
  (`FIRMA_TLS_CERT` y `FIRMA_TLS_CLAVE`), sin certificado de cliente, con la rotación de E7 y
  `origenes_pagina` en `https://`. Hace falta si el broker vive en otra máquina: WebAuthn solo
  funciona sin TLS en `localhost`. El certificado lo pone el operador; AgentGuard no instala CA en
  los navegadores.
