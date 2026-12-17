# SPEC-0009 — Identidad en el dashboard

> Estado: **aprobada** (decisiones D-01 a D-03) · Autor: Alex · Fecha: 2026-11-30
> Etapa 2 de la [hoja de ruta](../hoja-de-ruta.md), orden 3. Cierra lo que SPEC-0006 dejó fuera:
> «varios aprobadores con identidad propia».

## Objetivo
Hoy todo lo administrativo usa un solo secreto compartido, `AGENTGUARD_ADMIN_TOKEN`:
- la bandeja de aprobación, decidir y el estado de cada módulo;
- cerrar sesiones de contención;
- el estado del servidor MCP.

Quien lo tiene puede hacer todo, y en el registro de cada decisión queda `decidida_por = "admin"`.
Por eso, el registro de quién aprobó qué (SPEC-0006 H5) no dice quién fue. Además, el token se
pega a mano en cada pantalla y se pierde al recargar. Por eso hoy no se puede mostrar en el menú
cuántas aprobaciones esperan (decisión del 2026-11-28).

Esta spec agrega **personas con cuenta propia**: cada una inicia sesión en el dashboard, tiene un
rol, y su nombre queda en cada decisión. Es el requisito para la aprobación de a dos y para el
historial de la Tríada, que quedan para specs propias.

## Historias de usuario

### H1 (P1) — Cada persona entra con su propia cuenta
Como aprobador, quiero iniciar sesión con mi usuario, para no depender de un secreto compartido
que hay que pegar en cada pantalla.

- **E1.** `POST /api/v1/identidad/sesion` con `{"usuario", "clave"}`:
  - **si las credenciales son válidas:** responde `204` y fija la cookie de sesión
    `__Host-agentguard`, `HttpOnly`, `Secure` y `SameSite=Strict`, con `Path=/`. El prefijo
    `__Host-` exige `Path=/`; el ajuste se aprobó con el [plan](plan.md);
  - **si no lo son:** responde `401` con el mismo mensaje sin importar si falló el usuario o la
    clave, y con un tiempo de respuesta comparable (no revela qué usuarios existen).
- **E2.** El id de sesión es un valor al azar de 32 bytes. La base guarda solo su SHA-256: quien
  lea la tabla no puede usar las sesiones.
- **E3.** La sesión vence a los **30 minutos sin uso** y a las **12 horas desde el inicio**, lo
  que llegue primero. Una sesión vencida da `401`.
  *(SPEC-0025: lo que el dashboard consulta solo no cuenta como uso.)*
- **E4.** `DELETE /api/v1/identidad/sesion` cierra la sesión: la borra en la base y expira la
  cookie. `GET /api/v1/identidad/yo` devuelve `{"usuario", "nombre", "rol"}` o `401`.
- **E5.** El frontend muestra una pantalla de ingreso si no hay sesión. Con sesión, muestra el
  nombre y un botón para salir en el menú. **Ninguna pantalla vuelve a pedir el token.**

### H2 (P1) — Cada decisión queda con el nombre de quien la tomó
Como responsable de seguridad, quiero saber quién aprobó cada acción, para poder auditarla.

- **E6.** Al decidir una solicitud (SPEC-0006 E6), `decidida_por` guarda el `usuario` de la
  sesión, no `"admin"`. La bandeja y «Últimas decididas» muestran esa columna.
- **E7.** La auditoría en el log (`aprobacion.decision`) incluye al usuario. Lo mismo vale para el
  cierre de una sesión de contención (SPEC-0005 E9), donde hoy aparece `"admin"`.
- **E8.** Las decisiones anteriores a esta spec conservan `"admin"`: no se reescribe el historial.

### H3 (P1) — Lo que cada uno puede hacer depende de su rol
Como responsable, quiero que alguien pueda ver el estado sin poder aprobar, para dar acceso de
lectura sin dar poder de decisión.

- **E9.** Hay dos roles:

  | Rol | Puede |
  |---|---|
  | `lector` | ver el estado de todos los módulos, la bandeja y las decididas |
  | `aprobador` | lo mismo, y además decidir solicitudes y cerrar sesiones de contención |

- **E10.** Un `lector` que intenta decidir o cerrar una sesión recibe `403`. Sin sesión, la
  respuesta es `401`. Un token de agente nunca abre una sesión ni pasa como persona.
- **E11.** Las rutas que hoy piden el token de administración pasan a pedir una sesión de
  persona, con el rol que corresponda (D-02):
  - `secretos`, `egresos`, `inyeccion`, `aprobacion` y `mcp` `/estado`;
  - la bandeja de aprobación y decidir;
  - cerrar y listar sesiones de contención.

  Un `Authorization: Bearer` en estas rutas da `401`, sea cual sea el token.
- **E11b.** `AGENTGUARD_ADMIN_TOKEN` y `AGENTGUARD_ADMIN_TOKEN_FILE` dejan de usarse:
  - si siguen definidas, la app arranca igual;
  - las retira del entorno como antes, para que no queden en `/proc/self/environ`;
  - `/api/v1/secretos/estado` muestra el aviso «`AGENTGUARD_ADMIN_TOKEN` ya no se usa: bórrala;
    para scripts, crea una cuenta `lector`».

### H4 (P1) — Las cuentas se administran sin abrir una puerta nueva
Como quien opera AgentGuard, quiero crear, desactivar y restablecer cuentas desde la línea de
comandos, para no exponer un panel de usuarios en la web.

- **E12.** `python -m app.identidad <orden>` dentro del contenedor (`docker exec`; la imagen
  distroless no tiene shell, pero sí `python`):
  - `crear <usuario> --rol <rol> [--nombre <nombre>]`
  - `clave <usuario>`
  - `rol <usuario> <rol>`
  - `desactivar <usuario>`
  - `activar <usuario>`
  - `listar`
- **E13.** La clave se lee por la entrada estándar sin eco, nunca como argumento: un argumento
  queda en el historial y en `/proc/<pid>/cmdline`. Se exigen al menos 12 caracteres y se
  rechaza si es igual al usuario.
- **E14.** La clave se guarda con **scrypt** (`hashlib.scrypt`, sal de 16 bytes, parámetros en el
  propio hash para poder subirlos después). Nunca se guarda, registra ni devuelve en claro.
- **E15.** Desactivar una cuenta, cambiarle la clave o el rol **cierra todas sus sesiones** en el
  momento.
- **E16.** `usuario`: `^[a-z][a-z0-9._-]{2,31}$`. `nombre`: hasta 80 caracteres imprimibles. Un
  `usuario` no puede ser `admin`, para no confundirse con las decisiones anteriores (E8).

### H5 (P2) — Ataques al ingreso
Como responsable de seguridad, quiero que adivinar claves sea impráctico, porque una cuenta
`aprobador` libera acciones irreversibles.

- **E17.** Por usuario: tras **5 intentos fallidos en 15 minutos**, el ingreso de esa cuenta
  responde `429` durante 15 minutos, aunque la clave sea correcta. Por IP de origen: 20 fallos
  en 15 minutos dan `429` para cualquier usuario desde esa IP. Los contadores viven en memoria.
  El log no registra IP (regla de SPEC-0001), solo `ingreso-bloqueado` con el usuario.
- **E18.** CSRF:
  - la cookie es `SameSite=Strict`;
  - todo `POST` o `DELETE` autenticado por cookie exige además la cabecera
    `X-AgentGuard-CSRF: 1`, que un formulario de otro sitio no puede mandar;
  - un `Origin` presente y distinto del propio da `403`.
- **E19.** La respuesta del ingreso y las rutas con sesión llevan `Cache-Control: no-store`.

### H6 (P3) — Ver en el menú cuántas aprobaciones esperan
Como aprobador, quiero ver el número de pendientes sin entrar a la bandeja.

- **E20.** Con sesión, el menú muestra el número de solicitudes pendientes junto a «Aprobación».
  Lo actualiza cada 30 s y al volver a la pestaña. Sin sesión no se pide nada.
  *(SPEC-0025: esa consulta no renueva la sesión; antes una pestaña abierta solo vencía a las
  12 h.)*

## Requisitos funcionales
- **RF-01.** Las cuentas y las sesiones viven en PostgreSQL, en una migración nueva
  (`002_identidad.sql`). Ningún archivo ya aplicado se edita.
- **RF-02.** Con la base caída, el ingreso y toda ruta con sesión responden `503`. No hay un
  modo degradado que deje pasar a alguien sin verificar.
- **RF-03.** Ninguna clave, hash, id de sesión ni cookie aparece en logs, errores, `repr` ni
  respuestas. Los errores `422` no reflejan lo recibido, como el resto de la API.
- **RF-04.** El módulo nuevo `app/identidad` no importa a otros módulos de dominio. Los demás
  lo usan por su función pública, y `test_spec0004_sistema.py` lo verifica.
- **RF-05.** Las rutas de los agentes no cambian: siguen con su token Bearer. Una cookie de
  persona no sirve para ejecutar una acción ni para el MCP.
- **RF-06.** El tope de 1 MB, el límite de cuerpo y el resto de las defensas globales siguen
  igual.

## Casos borde
- **Dos pestañas:** comparten la cookie. Cerrar la sesión en una cierra la otra: el siguiente
  pedido da `401` y vuelve la pantalla de ingreso.
- **Desactivar a alguien mientras decide:** su `POST` siguiente da `401`. Una decisión ya
  confirmada queda con su nombre.
- **Bajar el rol de alguien con la bandeja abierta:** el siguiente intento de decidir da `403`.
  El rol se lee de la base en cada pedido, no de la cookie.
- **Sin ninguna cuenta creada:**
  - el ingreso responde `401` como siempre;
  - la pantalla de ingreso remite a quien administra AgentGuard; el comando para crear la primera
    cuenta (`python -m app.identidad crear …`) está en el README, no en la pantalla;
  - el log de arranque lo avisa una vez.
- **Un script que lee `/estado`:**
  - entra con una cuenta `lector`: `POST …/identidad/sesion` y `curl -c` / `-b` con la cookie;
  - como no usa `POST` ni `DELETE` después del ingreso, no necesita la cabecera CSRF;
  - el ingreso mismo no la exige, porque todavía no hay cookie que proteger.
- **Reloj:** los vencimientos se comparan en la base con `now()` o con el mismo reloj inyectable
  de SPEC-0006, para que las pruebas no esperen.
- **Ingreso con un usuario que no existe:** se calcula scrypt contra un hash de relleno para
  que el tiempo no lo delate (E1).
- **Cookie manipulada o de otro formato:** `401` sin consultar la base si no tiene la forma
  esperada.
- **Muchas sesiones viejas:** se borran las vencidas al crear una sesión nueva.

## Criterios de éxito
- Una decisión tomada en el dashboard queda en la base y en el log con el usuario de quien la
  tomó (E6, E7).
- Un `lector` no puede decidir ni cerrar sesiones: `403` en cada ruta de escritura (E10).
- Un sitio de otro origen no puede decidir con la cookie de una persona (E18).
- Tras 5 claves erróneas, la sexta, aunque sea correcta, da `429` (E17).
- Ninguna clave ni id de sesión aparece en los logs de una prueba manual completa con la imagen
  endurecida (RF-03).
- Las 5 capas en verde, con pruebas unitarias por escenario y de integración contra Postgres
  para las sentencias nuevas.

## Supuestos
- Hay pocas personas: decenas de cuentas, no miles. No hace falta paginar la lista.
- El dashboard se sirve por HTTPS o en `localhost`. Los navegadores aceptan cookies `Secure` en
  `http://localhost`; detrás de un proxy, el TLS lo termina el proxy.
- Una sola instancia de AgentGuard: los contadores de E17 en memoria bastan. Con varias, cada una
  cuenta por su lado, y eso queda anotado como límite.

## Fuera de alcance
- **Aprobación de a dos:** spec propia, construida sobre esta.
- **Historial de análisis de la Tríada:** spec propia (SPEC-0002 D-03).
- **Panel web para administrar cuentas:** las cuentas se administran por línea de comandos (E12).
- **Recuperar la clave por correo:** la restablece quien opera, con `clave <usuario>`.
- **Usar AgentGuard como proveedor de identidad para otros sistemas.**

## Decisiones (D-01 a D-03, antes preguntas abiertas; aprobadas por Alex el 2026-11-30)
- **D-01 — Claves locales con scrypt, no OIDC** (E12–E14).
  - **Por qué:** no agregan dependencias ni un servicio externo, y alcanzan para un equipo chico.
  - **Lo que se descartó:** OIDC delega la clave y el 2FA, pero suma una biblioteca,
    configuración por proveedor y una dependencia de red para entrar al dashboard.
- **D-02 — `AGENTGUARD_ADMIN_TOKEN` se elimina** (E11, E11b).
  - **Condición de Alex:** eliminarlo si había una opción mejor; si no, mantener la variable.
  - **Lo que se encontró:** ningún script lo consume.
    - El CI lo usa solo como ejemplo de variable sensible, para probar que sale de `/proc`.
      Esa prueba pasa a usar `AGENTGUARD_SECRETO_CI_FILE`.
    - `verificar.sh` no lo usa.
    - El compose de red aislada solo lo genera.
  - **La opción mejor:** un script entra con una cuenta `lector` como cualquier persona. Así
    queda un solo modelo de identidad, ningún secreto compartido, y todo acceso y toda decisión
    tienen nombre.
  - **Transición:** con la variable definida, la app arranca, la retira del entorno y avisa (E11b).
  - **Lo que se descartó:**
    - dejarlo solo de lectura para scripts: un secreto compartido más, sin uso real;
    - dejarlo con todos los permisos: decisiones sin nombre, justo lo que esta spec corrige.
- **D-03 — Sin segundo factor (TOTP) en esta spec.**
  - Va en una spec propia, junto a la aprobación de a dos.
  - La tabla de cuentas queda lista para sumarlo sin migrar datos.
  - **Lo que se descartó:** exigirlo ya a los `aprobador`. Suma enrolamiento, códigos de
    respaldo y pruebas, y lleva la spec de tamaño medio a grande.
