# SPEC-0011 — Gestor de secretos externo

> Estado: **aprobada** (Alex, 2026-12-02) · Autor: Alex · Fecha: 2026-12-02 · Plan: [plan.md](plan.md)
> Etapa 2 de la [hoja de ruta](../hoja-de-ruta.md), orden 5. Sigue a
> [SPEC-0010](../0010-broker-aparte/spec.md): el broker aparte es el único proceso con
> credenciales, y esta spec cambia **de dónde** las saca.

## Objetivo
Hoy el broker recibe las credenciales de terceros por variables de entorno
(`AGENTGUARD_SECRETO_*` o sus `_FILE`) y las tiene en memoria **desde que arranca hasta que se
reinicia**. Eso trae tres problemas:
- **Rotar una credencial exige reiniciar el broker.** En la práctica, se rota poco.
- **Una credencial que se filtra sirve hasta que alguien la revoca a mano.** No hay vencimiento.
- **Los valores viven en archivos `.env` del equipo que despliega.** Están fuera de cualquier
  control de acceso, versionado o auditoría.

Esta spec suma una segunda `FuenteSecretos`, que lee los secretos de un **gestor externo**
(HashiCorp Vault u OpenBao, D-01) en el momento de usarlos, con una caché de vida corta. El
broker se autentica ante el gestor con una identidad propia y un token que vence. El resto de
AgentGuard no cambia: ni el proceso principal, ni el agente, ni las acciones.

### Qué protege y qué no
- **Protege contra credenciales de larga vida y contra la rotación manual.** Rotar en el gestor
  llega al broker sin reiniciarlo, y el gestor audita cada lectura.
- **Acota la ventana de una filtración del broker.** Quien lo comprometa obtiene los secretos y el
  token del gestor, pero ese token vence y se puede revocar en un solo lugar.
- **No genera credenciales dinámicas por petición.** Eso sería emitir un token de GitHub distinto
  por cada acción. Queda fuera de alcance (D-02).

## Historias de usuario

### H1 (P1) — El broker lee los secretos del gestor
Como responsable de seguridad, quiero que las credenciales vivan en un gestor con control de acceso
y auditoría, y no en archivos `.env`.

- **E1.** Con la fuente `vault` configurada, el broker:
  - obtiene cada secreto declarado del gestor (motor KV v2), con su nombre de AgentGuard
    (`github_token`) apuntando a una ruta y una clave del gestor;
  - ignora los `AGENTGUARD_SECRETO_*` y avisa, solo con los nombres. Hay una sola fuente por
    broker: mezclarlas haría ambiguo de dónde salió cada valor.
- **E2.** El broker entra al gestor con **AppRole**, usando `role_id` y `secret_id`:
  - Los dos llegan como `<VARIABLE>_FILE` y pasan por el mismo arranque endurecido que los secretos
    (entorno limpio por `memfd`).
  - Se agregan a `SENSIBLES` en `arranque.py`.
  - El token que recibe vive solo en memoria y se renueva antes de vencer. Si ya no se puede
    renovar, el broker vuelve a autenticarse.
- **E3.** El canal hacia el gestor es fijo, con la dirección en la configuración del broker. No pasa
  por la `Salida`: el gestor está en una red interna y la `Salida` solo permite IP públicas. Tiene
  las mismas garantías que el canal hacia el broker (SPEC-0010 P-05):
  - sin proxies del entorno;
  - sin redirecciones;
  - tope de tamaño y de tiempo;
  - errores sin la URL, sin la ruta del secreto y sin el token.

  La dirección es `https://`. Se acepta `http://` solo hacia `localhost` o con
  `SECRETOS_HTTP_LOCAL`, igual que las acciones.
- **E4.** Ningún log, error, `repr` ni respuesta del broker trae un valor, el token del gestor ni
  el `secret_id` (SPEC-0003 RF-02).

### H2 (P1) — Rotar sin reiniciar
Como operador, quiero rotar una credencial en el gestor y que el broker la use sin reiniciarlo.

- **E5.** Cada secreto se guarda en caché a lo sumo `ttl_s` (300 s por defecto, de 10 a 3 600).
  Vencida la caché, la siguiente acción que lo usa vuelve a leerlo del gestor. Un secreto rotado se
  usa, a más tardar, `ttl_s` después de cambiar.
- **E6.** El valor anterior de un secreto rotado **sigue en el DLP** del broker hasta el próximo
  reinicio:
  - una respuesta que lo traiga se limpia;
  - una petición que intente sacarlo se bloquea (`dlp.secreto_cargado`).

  El DLP solo suma valores y nunca los quita (SPEC-0003 RF-05). El valor nuevo se suma en cuanto
  se lee.
- **E7.** Al arrancar, el broker lee todos los secretos declarados para registrar sus variantes en
  el DLP antes de la primera petición (SPEC-0010 E14). Si el gestor no responde, el broker arranca
  igual: queda sin secretos (E8) y reintenta.

### H3 (P1) — Si el gestor cae, falla cerrado
Como responsable de seguridad, quiero que una caída del gestor no deje acciones sin control ni
bloquee el resto de AgentGuard.

- **E8.** Si el gestor no responde, o responde un error, al leer un secreto con la caché vencida,
  la acción responde `503` (`sin_secreto`, reintentable), igual que hoy cuando falta un secreto.
  Nunca se usa un valor con la caché vencida, ni siquiera durante una caída (D-03).
- **E9.** Una caída del gestor no afecta las acciones sin secreto ni el resto del broker. Tampoco
  afecta `/filtrar`, que sigue usando las variantes ya registradas.
- **E10.** Las lecturas fallidas no golpean al gestor: tras una falla, ese secreto espera al menos
  5 s antes de volver a pedirse.

### H4 (P2) — Ver el estado sin ver los valores
Como operador, quiero saber si el broker llega al gestor y qué secretos tiene.

- **E11.** `GET /api/v1/secretos/estado` y la pantalla Secretos agregan:
  - la fuente (`entorno` o `vault`);
  - si el gestor está alcanzable;
  - cuándo fue la última lectura correcta de cada secreto;
  - los secretos declarados que no se pudieron leer.

  Solo muestran nombres, nunca rutas del gestor ni valores. Las rutas son configuración del broker,
  no del dashboard.
- **E12.** `GET /api/v1/health/dependencias` no consulta al gestor: depende del broker, y es el
  broker quien lo informa en su estado.

### H5 (P2) — Se prueba en local como un servicio más
Como desarrollador, quiero levantar todo con un gestor de prueba sin cuentas en la nube.

- **E13.** `docker-compose.override.ejemplo.yml` suma un servicio de gestor en modo desarrollo,
  con un script que:
  - activa AppRole;
  - crea una política de solo lectura sobre `agentguard/*`;
  - deja el `role_id` y el `secret_id` en archivos ignorados por git.

  Avisa en claro que el modo desarrollo no es para producción.
- **E14.** La red aislada (SPEC-0008) puede usar el gestor en una red alcanzable **solo por el
  broker**: ni `app` ni el agente lo ven. Lo comprueba `verificar.sh`.

## Casos borde
- **Secreto que no está en el gestor, o clave que falta en la ruta:** no cargado. La acción
  responde `503`, y el estado lo lista como no leído.
- **Valor de menos de 8 caracteres o con saltos de línea:** se rechaza igual que en `FuenteEntorno`,
  y el log da solo el nombre.
- **Política sin permiso de lectura (403 del gestor):** igual que un secreto que falta. No se
  reintenta antes de que pasen los 5 s.
- **`secret_id` vencido o revocado:** el broker no puede autenticarse. Queda sin secretos, con el
  estado «gestor: sin acceso», y reintenta con espera creciente hasta 60 s.
- **Rotación a mitad de una acción:** la acción usa el valor que leyó al empezar. La caché se
  actualiza para la siguiente.
- **Muchas acciones a la vez con la caché vencida:** se hace una sola lectura al gestor por secreto,
  y las demás la esperan.
- **Respuesta del gestor enorme o que no es JSON:** se corta en el tope y se trata como falla. El
  error no trae el contenido.

## Requisitos funcionales
- **RF-01.** Nueva `FuenteVault`, que implementa `FuenteSecretos` sin cambiar su interfaz.
  `EjecutorLocal` y el proceso principal no se modifican, salvo el estado (E11).
- **RF-02.** La fuente se elige en la configuración del broker. Por defecto es `entorno`, así un
  despliegue actual no cambia.
- **RF-03.** Caché por secreto con `ttl_s`, lectura única concurrente y espera tras una falla
  (E5, E10).
- **RF-04.** Toda variante leída se registra en el DLP del broker y no se borra (E6).
- **RF-05.** Las credenciales de AppRole y el token del gestor nunca salen del broker ni se
  escriben en ningún lado (E2, E4).
- **RF-06.** Un solo módulo nuevo importa `httpx` para el gestor, o se reutiliza el canal de
  `interno.py`. La prueba de arquitectura lo acepta de forma explícita.

## Criterios de éxito
- Rotar un secreto en el gestor cambia el valor que usa el broker en ≤ `ttl_s`, sin reiniciar. Lo
  verifica una prueba con un gestor simulado y la validación manual.
- Tras una rotación, el valor anterior sigue bloqueado por el DLP del broker.
- Con el gestor caído, las acciones con secreto responden `503` una vez vencida la caché. Las
  demás funcionan.
- Ninguna salida (logs, errores, estado, respuestas) contiene un valor, el token ni el
  `secret_id`, comprobado como en SPEC-0010 T18.
- Leer del gestor con la caché vencida suma < 50 ms (p50) en local.
- Las 5 capas en verde.

## Supuestos
- El gestor habla el API HTTP de Vault: KV v2 y AppRole. OpenBao lo implementa igual.
- El gestor lo administra quien despliega: AgentGuard no crea políticas ni secretos en él, salvo en
  el script de desarrollo de E13.
- Un solo gestor y un solo *mount* KV por broker.

## Fuera de alcance
- Credenciales dinámicas por petición, como motores de GitHub o de bases (D-02).
- Secret Manager de AWS o de GCP. La interfaz los permite, cada uno en su propia spec.
- Autenticación por Kubernetes o por identidad de la nube. Por ahora solo AppRole.
- HTTPS o mTLS entre `app` y el broker (ya está en «Para más adelante»).

## Decisiones (Alex, 2026-12-02)
- **D-01. OpenBao primero.** El compose de ejemplo y las pruebas usan OpenBao, y el código se
  escribe contra el API HTTP de Vault (KV v2 y AppRole), así sirve con los dos. OpenBao tiene
  licencia abierta (MPL); Vault tiene BSL desde 2023.
- **D-02. «Vida corta» es caché más token del gestor que vence.** Las credenciales dinámicas
  dependen del destino (GitHub App, bases), cada uno con su motor: irán en una spec aparte cuando
  haya un destino concreto.
- **D-03. Sin valores vencidos.** Con el gestor caído y la caché vencida, la acción responde `503`
  (E8). Un valor vencido puede ser justo uno que se rotó porque se filtró. No hay `gracia_s`.
