# SPEC-0010 — Secret Broker en su propio proceso

> Estado: **aprobada** (decisiones D-01 a D-03) · Autor: Alex · Fecha: 2026-12-02
> Etapa 2 de la [hoja de ruta](../hoja-de-ruta.md), orden 4. Cierra el riesgo residual que
> [SPEC-0003](../0003-secret-broker/plan.md) aceptó: «proceso separado para el broker (opción 6)».

## Objetivo
Hoy las credenciales de terceros (`AGENTGUARD_SECRETO_*`) viven en el mismo proceso que todo lo
demás. Ese proceso:
- sirve el frontend;
- parsea manifiestos de la Tríada;
- habla JSON-RPC con clientes MCP;
- inspecciona HTML hostil;
- consulta Postgres;
- atiende el dashboard.

Una falla en cualquiera de esas piezas (una ejecución remota, una lectura arbitraria de memoria o
de archivos) entrega **todas** las credenciales de una vez. Las mitigaciones de SPEC-0003 E17
(sin volcados de memoria, no *dumpable*, solo lectura, sin *capabilities*) dificultan sacarlas
desde afuera, pero no desde adentro del proceso.

Esta spec mueve los secretos a un **proceso aparte, el broker**, que hace una sola cosa: ejecutar
las acciones configuradas inyectando su credencial. El proceso principal pasa a pedirle «ejecuta
`crear_issue` con estos parámetros» y recibe la respuesta ya limpia. **Ningún valor de un secreto
entra jamás al proceso principal.**

### Qué protege y qué no
- **Protege la confidencialidad de las credenciales.** Quien comprometa el proceso principal no
  puede leer ni sacar un token.
- **No protege contra el uso indebido.** Quien comprometa el proceso principal puede pedir al
  broker las acciones configuradas, con parámetros válidos, saltándose la contención y la
  aprobación, que siguen en el proceso principal. El daño queda acotado a lo que las acciones
  permiten y al límite global del broker (E11). Llevar la aprobación al broker queda fuera de
  alcance.

## Historias de usuario

### H1 (P1) — Las credenciales viven solo en el broker
Como responsable de seguridad, quiero que las credenciales estén en un proceso que no expone nada
al agente ni al navegador, para que una falla del resto de AgentGuard no las entregue.

- **E1.** La misma imagen arranca el broker con `python -m app.broker`:
  - lee `SECRETOS_CONFIG`, `EGRESOS_CONFIG`, los `AGENTGUARD_SECRETO_*` (y sus `_FILE`) y su
    propio token de servicio (E9);
  - pasa por el mismo endurecimiento del arranque: entorno limpio por `memfd`, sin volcados de
    memoria y no *dumpable*;
  - no abre la base, no sirve el frontend y no tiene rutas para agentes ni personas.
- **E2.** Con `SECRETOS_BROKER_URL` definido, el proceso principal usa el broker remoto y **no
  carga secretos**. Si igual recibe variables `AGENTGUARD_SECRETO_*` (o sus `_FILE`), hace lo
  siguiente:
  - las retira del entorno sin conservar el valor;
  - lo registra en el log, solo con los nombres de las variables;
  - `/api/v1/secretos/estado` muestra el aviso «Hay secretos en el proceso principal: van solo en
    el broker».
- **E3.** No existe ninguna forma de que el proceso principal obtenga el valor de un secreto:
  - ninguna ruta del broker devuelve un valor, su largo ni un prefijo;
  - las respuestas de las APIs externas salen del broker ya limpias (SPEC-0003 E12);
  - el estado del broker trae solo nombres y si están cargados.
- **E4.** Sin `SECRETOS_BROKER_URL`, todo funciona como hoy, en el mismo proceso. Es el **modo
  integrado** (definido en D-02), y en él `/api/v1/secretos/estado` y la pantalla Secretos muestran el aviso
  «Credenciales en el proceso principal: usa el broker aparte».

### H2 (P1) — Para el agente nada cambia
Como quien integra un agente, quiero que el broker aparte no me obligue a cambiar nada, para
adoptarlo sin tocar el runtime.

- **E5.** REST (`POST /api/v1/secretos/acciones/{accion}`), MCP (`tools/call`), la contención
  (SPEC-0005), la aprobación (SPEC-0006) y el aviso por webhook (SPEC-0006 E13) responden igual en
  los dos modos: mismos códigos, mismos cuerpos y misma auditoría.
- **E6.** Si el broker no responde o tarda más que su tope:
  - la acción responde `503`, que es reintentable, y nunca `500`;
  - el error no revela la dirección del broker;
  - el resto de AgentGuard sigue funcionando: Tríada, egreso web, dashboard e identidad.
- **E7.** `GET /api/v1/health` no consulta al broker (SPEC-0001 D-01).
  `GET /api/v1/health/dependencias` sí, con 2 s de tope, y lo informa como una dependencia más.

### H3 (P1) — El broker no confía en el proceso principal
Como responsable de seguridad, quiero que el broker trate al proceso principal como no confiable,
para que comprometerlo no sirva para dirigir una credencial a otro destino.

- **E8.** El proceso principal manda solo tres cosas: el **id de la acción**, los **parámetros**
  y el **id del agente**, este último solo para la auditoría. Nunca una URL, una cabecera, un
  método ni el nombre de un secreto. El broker hace todo esto con **su propia copia** de la
  configuración:
  - vuelve a validar los parámetros;
  - arma la petición;
  - aplica la allowlist, el DLP y las IP públicas con conexión a la IP verificada (SPEC-0004);
  - envía la petición;
  - limpia la respuesta.
  Una acción que no existe da `404`, y unos parámetros inválidos dan `422` sin reflejar el valor.
- **E9.** El broker acepta solo peticiones con su token de servicio
  (`AGENTGUARD_BROKER_TOKEN`, comparado en tiempo constante). Sin él responde `401`. El token
  autoriza a **usar** acciones, nunca a leer un secreto (E3).
- **E10.** El broker escucha solo en la red interna que comparte con el proceso principal. En el
  despliegue con red aislada (SPEC-0008), el agente no lo alcanza. `verificar.sh` lo comprueba.
- **E11.** El broker aplica un **límite global de ejecuciones por minuto**. No depende del id de
  agente que declara el proceso principal, porque ese id lo puede falsear. Por defecto es 120 y
  se cambia en `SECRETOS_CONFIG`. Pasado el límite responde `429` con `Retry-After`, y el proceso
  principal devuelve ese mismo `429`.
- **E12.** El broker registra cada ejecución en su propio log de auditoría con una línea JSON:
  agente declarado, acción, resultado y milisegundos. No registra parámetros, cuerpo ni cabeceras,
  igual que SPEC-0003 E14.

### H4 (P2) — El DLP sigue viendo los secretos sin tenerlos
Como responsable de seguridad, quiero que la regla `secreto_cargado` del DLP (SPEC-0004) siga
cubriendo el egreso web, para que un secreto que llegó al agente por otra vía no salga por ahí.

- **E13.** En modo aparte, la salida del proceso principal le pregunta al broker si el contenido
  escrito por el agente contiene algún secreto cargado:
  - la respuesta es solo sí o no, sin decir cuál ni dónde;
  - solo calza un secreto **completo**: una búsqueda por partes no revela prefijos;
  - las preguntas pasan por el límite de E11;
  - si el broker no responde, el egreso se bloquea con `503`.
- **E13b.** Lo mismo vale para la respuesta del egreso web: hoy se limpia de secretos antes de
  entrar a la sesión. En modo aparte, el broker la limpia y devuelve el texto con `[SECRETO]` en
  lugar del valor. No revela nada que el proceso principal no tuviera ya, porque el texto se lo
  mandó él.
- **E14.** Las acciones ejecutadas en el broker pasan por su propio DLP con sus propios secretos
  antes de salir (E8).

### H5 (P2) — Se despliega como un servicio más
Como quien opera AgentGuard, quiero que el compose de desarrollo y el de red aislada ya traigan
el broker aparte, para no tener que armarlo a mano.

- **E15.** `docker-compose.yml` y `despliegue/red-aislada/compose.yml` agregan el servicio
  `broker`, con la misma imagen y el mismo endurecimiento (`read_only`, `cap_drop: ALL`,
  `no-new-privileges`):
  - los secretos de terceros pasan del servicio `app` al servicio `broker`;
  - `app` recibe solo `SECRETOS_BROKER_URL` y el token de servicio;
  - en red aislada, el broker está en la red `salida` (Internet) y en una red interna nueva
    `secretos` que solo comparte con `app`, y no en `agente` ni en `datos`.
- **E16.** `verificar.sh` (SPEC-0008) suma estos chequeos:
  - el contenedor `app` no tiene ninguna variable `AGENTGUARD_SECRETO_*` (`docker inspect` y
    `/proc/1/environ` leído con `python`);
  - el agente no alcanza al broker;
  - una acción de ejemplo funciona de punta a punta.
- **E17.** La pantalla Secretos y su estado muestran:
  - el modo (`aparte` o `integrado`);
  - si el broker responde;
  - los secretos que el broker informa como cargados, con nombres y nunca valores.

## Casos borde
- **El broker reinicia en medio de una acción:** la acción responde `503`. Si estaba aprobada, el
  boleto ya se consumió, igual que hoy con una API externa caída: se consume **antes** de enviar
  para que dos reintentos simultáneos no ejecuten dos veces (SPEC-0006). Hace falta una nueva
  aprobación. Se prefiere pedir otra aprobación antes que arriesgar una ejecución doble.
- **Las dos configuraciones no coinciden** (la acción existe en el proceso principal y no en el
  broker, o al revés): el broker responde `404` y el proceso principal responde `503` con «La
  acción no está disponible». `/estado` lo muestra como aviso, con los nombres que difieren.
- **Falta `AGENTGUARD_BROKER_TOKEN` o es corto (menos de 32 caracteres):** el broker no arranca,
  porque falla cerrado. El proceso principal arranca, pero las acciones responden `503`.
- **Un secreto está cargado en los dos procesos a la vez:** aplica E2. Se ignora en el principal.
- **Una respuesta de una API externa trae el secreto codificado** (base64 o URL): el broker la
  limpia con las mismas variantes de hoy (`variantes`).

## Requisitos funcionales
- **RF-01.** Se agrega un módulo de proceso `app/broker` (o el nombre que fije el plan). El
  proceso principal no lo importa por dentro: le habla por HTTP.
- **RF-02.** Con `SECRETOS_BROKER_URL`, el proceso principal no tiene ninguna instancia de
  `FuenteSecretos` con valores. Una prueba lo verifica.
- **RF-03.** La red saliente sigue saliendo solo de `app/egresos/salida.py`, en los dos procesos.
  La llamada del proceso principal al broker es la única excepción, va a una red interna y se
  declara en la prueba de arquitectura.
- **RF-04.** El protocolo entre procesos usa modelos Pydantic, un tope de tamaño de 1 MB y errores
  sin valores. El broker trata todo lo que recibe como entrada hostil.
- **RF-05.** Todas las pruebas existentes del broker, MCP y aprobación pasan en los dos modos.

## Criterios de éxito
- En el despliegue con red aislada, `verificar.sh` pasa todos sus chequeos, los de SPEC-0008 y los
  de E16.
- Con un secreto de prueba conocido, el valor **no aparece** en ninguna de estas fuentes del
  contenedor `app`:
  - entorno, `/proc/1/environ` y `docker inspect`;
  - logs;
  - respuestas;
  - un volcado de `/proc/1/maps` y la memoria legible del proceso, leído desde el mismo contenedor
    con `python`, como prueba manual.
- La latencia extra que agrega el salto al broker es menor que 20 ms (p50) en local.
- Las 5 capas pasan en verde.

## Supuestos
- Una sola imagen, dos comandos de arranque. Sigue siendo un monolito en código; esto cambia solo
  el despliegue.
- El broker corre con un solo worker, porque el límite global vive en memoria.
- El canal entre procesos es HTTP sin TLS dentro de una red Docker interna, por ahora (D-03).

## Fuera de alcance
- Llevar la contención o la aprobación al broker, para que verifique el boleto por su cuenta.
  Queda como riesgo residual explícito (ver «Qué protege y qué no»).
- Gestor de secretos externo y credenciales de vida corta: hoja de ruta, orden 5.
- HTTPS o mTLS entre procesos (ver D-03): la URL lo admitirá, pero los certificados van en una
  spec propia.

## Decisiones
- **D-01 — El broker corre en un contenedor aparte, con la misma imagen.** Así tiene su propio
  espacio de procesos, su propio entorno, su propia red y su propio sistema de archivos: desde el
  contenedor `app` no se ve. Se descartó un segundo proceso en el mismo contenedor, porque compartiría
  usuario y sistema de archivos y, en una imagen sin shell, necesitaría un supervisor.
- **D-02 — Se mantiene el modo integrado, solo para desarrollo y pruebas.** Los dos compose usan el
  modo aparte. Se descartó eliminarlo, porque toda prueba unitaria y todo uso local necesitarían
  dos procesos.

  **Qué es el modo integrado:** es AgentGuard tal como funciona hoy, antes de esta spec. Se activa
  cuando **no** está definido `SECRETOS_BROKER_URL`:

  | | Modo aparte | Modo integrado |
  |---|---|---|
  | Dónde viven los secretos | solo en el contenedor `broker` | en el mismo proceso que todo lo demás |
  | Quién arma y envía las acciones | el broker | el proceso principal, con el código de hoy |
  | Qué lo activa | `SECRETOS_BROKER_URL` definido | `SECRETOS_BROKER_URL` sin definir |
  | Para qué sirve | despliegue real y los dos compose | `uvicorn --reload`, pruebas unitarias, demos rápidas |
  | Qué avisa | nada | E4 en `/estado` y en la pantalla Secretos |

  El modo integrado **no es un modo inseguro aparte**: conserva todas las protecciones de
  SPEC-0003 a SPEC-0006. Lo único que no tiene es la separación de esta spec, así que una falla
  del proceso principal vuelve a exponer las credenciales. Por eso el aviso es permanente y no se
  puede apagar.
- **D-03 — HTTP en una red Docker interna, con el token de servicio.** Es simple, se prueba con los
  mismos dobles y `verificar.sh` lo comprueba. Se descartó un *socket* Unix en un volumen
  compartido, porque ata los dos contenedores a un volumen y complica `read_only`.

  **Más adelante, HTTPS o mTLS:** hoy el canal no lleva TLS porque no sale de una red Docker
  interna que solo comparten `app` y `broker`. Si el broker pasa a otra máquina, o si se quiere
  que el token de servicio no viaje en claro ni dentro de esa red, la URL acepta `https://` y el
  plan deja la puerta abierta. La gestión de certificados (CA propia, rotación, mTLS) va en una
  spec propia; se anota en la hoja de ruta.
