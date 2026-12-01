# SPEC-0009 — Plan

> Estado: **aprobado** (Alex, 2026-11-30) · Spec: [spec.md](spec.md) · Tareas: [tasks.md](tasks.md)

## Contexto técnico
- **Hoy** cada ruta administrativa compara `Authorization: Bearer` con `AGENTGUARD_ADMIN_TOKEN`
  (`RegistroAgentes.es_admin`, en `app/agentes/identidad.py`).
  - Lo hacen 9 rutas en 5 módulos: `secretos`, `egresos`, `inyeccion`, `aprobacion` y `mcp`.
  - `Puerta.decidir` guarda `decidida_por = "admin"` y la contención audita el cierre como
    `"admin"`.
- **En el frontend**, `componentes.tsx` tiene el campo del token y `cabeceraAdmin()` arma la
  cabecera. El token vive en el estado de cada página: Aprobación, Egresos, Inyección y Secretos.
- **Lo que se reutiliza:**
  - Postgres, migraciones numeradas y `ConexionPostgres`;
  - el reloj inyectable de SPEC-0006;
  - `sanear` (texto imprimible);
  - `arranque.py`, que resuelve `<VARIABLE>_FILE` y retira lo sensible de `/proc`.
- **Sin dependencias nuevas:** scrypt viene en `hashlib`, `getpass` y `secrets` en la biblioteca
  estándar, y las cookies en Starlette.

## Estructura
```
backend/app/identidad/            # módulo nuevo; importa solo app.base y app.core
  __init__.py                     # público: Persona, Rol, router, crear_identidad, lector, aprobador
  claves.py                       # scrypt: derivar, verificar (tiempo constante), hash de relleno
  almacen.py                      # Protocol Almacen + AlmacenPostgres (personas y sesiones)
  servicio.py                     # Identidad: ingresar, persona_de, cerrar; límites de E17
  dependencias.py                 # lector() / aprobador(): Depends de FastAPI + CSRF (E18)
  rutas.py                        # POST/DELETE /identidad/sesion, GET /identidad/yo
  __main__.py                     # CLI (E12): crear, clave, rol, desactivar, activar, listar
backend/db/postgres/002_identidad.sql
frontend/src/identidad.ts         # lógica sin JSX: estado de sesión, cabecera CSRF, interpretar 401/403
frontend/src/paginas/Ingreso.tsx  # formulario de ingreso
```
Se cambian:
- **Los routers de los 5 módulos:** cambian `es_admin` por la dependencia.
- **`Puerta.decidir`, la bandeja y `Contencion.cerrar`:** reciben el usuario.
- **`app/agentes/identidad.py`:** pierde el token de administración.
- **`arranque.py`:** la variable sigue en `SENSIBLES`, para retirarla.
- **`main.py`:** crea la `Identidad` y suma su router.
- **El CI:** la prueba de `/proc` pasa a usar otra variable.
- **Frontend:** `App.tsx`, el menú, `api/cliente.ts`, `componentes.tsx` y las 4 páginas.

Dependencias: `{secretos, egresos, inyeccion, aprobacion, mcp} → identidad → {base, core}`.
`app/identidad` no importa ningún módulo de dominio, y `test_spec0004_sistema.py` suma la regla.

## Modelo de datos (`002_identidad.sql`)
```sql
CREATE TABLE personas (
    usuario        text PRIMARY KEY CHECK (usuario ~ '^[a-z][a-z0-9._-]{2,31}$' AND usuario <> 'admin'),
    nombre         text NOT NULL,
    rol            text NOT NULL CHECK (rol IN ('lector', 'aprobador')),
    clave          text NOT NULL,          -- "scrypt$n$r$p$sal_b64$hash_b64" (E14)
    activa         boolean NOT NULL DEFAULT true,
    creada         timestamptz NOT NULL,
    cambiada       timestamptz NOT NULL    -- último cambio de clave, rol o estado
);
CREATE TABLE sesiones_personas (
    id             bytea PRIMARY KEY,      -- SHA-256 del id de la cookie (E2)
    usuario        text NOT NULL REFERENCES personas (usuario) ON DELETE CASCADE,
    creada         timestamptz NOT NULL,
    usada          timestamptz NOT NULL
);
CREATE INDEX sesiones_personas_por_usuario ON sesiones_personas (usuario);
```
- **TOTP (D-03):** cuando llegue, va como columnas nuevas y anulables en `personas`. Las filas
  existentes no se tocan.
- **Sin campo de «último ingreso» ni historial de ingresos:** esa información va al log.

## Decisiones de diseño
- **Validar una sesión es una sola sentencia** (E3, casos borde de rol y desactivación):
  ```sql
  UPDATE sesiones_personas s SET usada = $2
    FROM personas p
   WHERE s.id = $1 AND p.usuario = s.usuario AND p.activa
     AND s.usada > $2 - interval '30 minutes' AND s.creada > $2 - interval '12 hours'
  RETURNING p.usuario, p.nombre, p.rol
  ```
  - El rol y el estado se leen en cada pedido, así que un cambio rige desde el pedido siguiente.
  - `$2` viene del reloj inyectable: las pruebas no esperan.
  - Se descartó una cookie firmada sin estado (JWT): no se puede revocar al desactivar (E15).
- **Cookie `__Host-agentguard`** (ajuste a E1: `Path=/` en vez de `/api`).
  - El prefijo `__Host-` obliga a `Secure`, a `Path=/` y a no llevar `Domain`. Así, ni un
    subdominio ni una respuesta HTTP pueden fijarla o reemplazarla (*cookie tossing*).
  - Con `Path=/api` el navegador la rechazaría.
  - El frontend no la ve (`HttpOnly`) y se envía también al pedir el HTML estático. No es un
    riesgo: esas rutas no la leen.
- **scrypt**, con `n=2**15, r=8, p=1, dklen=32` (unos 32 MB y 50–100 ms).
  - **Fuera del event loop:** corre con `asyncio.to_thread`.
  - **A lo sumo 4 a la vez** (`asyncio.Semaphore`): una ráfaga de ingresos no agota la memoria.
  - **Si el semáforo está lleno**, el pedido espera. No se rechaza, porque rechazar por carga
    delataría actividad.
  - **Usuario inexistente:** se verifica contra un hash de relleno, calculado al arrancar con
    los mismos parámetros (E1).
- **Los límites de E17 son ventanas deslizantes en memoria**, por usuario y por IP.
  - Se cuentan solo los fallos, y un éxito limpia el contador del usuario.
  - La IP es `request.client.host`, sin confiar en `X-Forwarded-For`: AgentGuard no sabe si
    hay un proxy delante.
  - Los diccionarios se podan al consultarlos, con un máximo de 10.000 claves: un atacante con
    muchas IP no puede hacerlos crecer sin fin.
- **La autorización es una dependencia de FastAPI:** `Annotated[Persona, Depends(lector)]` o
  `Depends(aprobador)`.
  - Lanza `SinPersona(401)`, `SinPermiso(403)` o `ServicioNoDisponible(503)`, y el manejador
    responde `{"detail": ...}`.
  - `aprobador` además verifica E18 en `POST` y `DELETE`: exige `X-AgentGuard-CSRF: 1` y, si
    llega `Origin`, que sea el mismo que `Host`.
  - **Se descartó un middleware global:** dejaría la regla lejos de cada ruta y obligaría a
    excepciones para las rutas de agentes.
- **`DELETE /inyeccion/sesiones/{id}`:** el agente dueño sigue cerrando la suya con su token, y
  la persona con rol `aprobador` cierra cualquiera.
  - La ruta prueba primero la cookie y luego el Bearer del agente.
  - Una persona `lector` recibe `403` aunque también mande un token de agente válido: no se
    mezclan identidades.
- **El usuario llega a `Puerta.decidir(…, por=persona.usuario)`** y a
  `Contencion.cerrar(…, por=…)`. El log de auditoría lo incluye.
  - Es seguro registrarlo: el usuario sigue una forma acotada (E16) y no es un secreto.
- **Transición de `AGENTGUARD_ADMIN_TOKEN` (D-02):**
  - `Identidades` deja de guardarla y solo la retira del entorno (`_leer` sin hash).
  - Si estaba definida, deja el aviso en `avisos_obsoletos`, y `/secretos/estado` lo muestra.
  - `arranque.py` la mantiene en `SENSIBLES`: su `_FILE` se resuelve y no queda en
    `/proc/self/environ`.
- **CLI.** `python -m app.identidad`:
  - **Base:** se conecta con `DATABASE_URL` o `DATABASE_URL_FILE`, que se resuelve con la función
    pública de `arranque`, y aplica las migraciones con el mismo candado antes de operar.
  - **Clave:** se lee con `getpass` dos veces si hay TTY (`docker exec -it`). Sin TTY se lee una
    línea de la entrada estándar, para automatizar con un archivo y sin argumentos.
  - **Salida:** nunca imprime la clave ni el hash. La salida es `ok: <acción> <usuario>`, o un
    error que nombra el campo.
- **Frontend:**
  - **`api/cliente.ts`:** manda `credentials: "same-origin"` y `X-AgentGuard-CSRF: 1` en todo
    `POST` o `DELETE`.
  - **Un `401` desde cualquier pantalla** vuelve a la de ingreso, porque la sesión venció.
  - **`App.tsx`:** pide `GET /identidad/yo` al cargar. Sin sesión, muestra `Ingreso`; con
    sesión, el menú con el nombre, el rol y «Salir».
  - **Se eliminan** el campo del token y `cabeceraAdmin`.
  - **Rol `lector`:** los botones de decidir y cerrar sesiones se ocultan. El backend de todos
    modos responde `403`.
- **Contador del menú (E20):** usa `contadores.pendiente`, que `/aprobacion/estado` ya devuelve.
  - Lo pide cada 30 s y en `visibilitychange`.
  - Si el pedido falla, muestra el número anterior atenuado; no muestra un error.

## Contratos
| Ruta | Quién | Respuestas |
|---|---|---|
| `POST /api/v1/identidad/sesion` `{"usuario","clave"}` | cualquiera | `204` + `Set-Cookie`, `401`, `422` (sin reflejar), `429` + `Retry-After`, `503` |
| `DELETE /api/v1/identidad/sesion` | con cookie + CSRF | `204` (también si la sesión ya no existía), `403` sin CSRF |
| `GET /api/v1/identidad/yo` | con cookie | `200 {"usuario","nombre","rol"}`, `401` |
| `GET …/{secretos,egresos,inyeccion,aprobacion,mcp}/estado`, `GET /aprobacion/solicitudes[/{id}]` | `lector` o más | como hoy; sin sesión `401` |
| `POST /aprobacion/solicitudes/{id}/decision` | `aprobador` + CSRF | como hoy; `403` si es `lector` o falta CSRF |
| `DELETE /inyeccion/sesiones/{id}` | `aprobador` + CSRF, o el agente dueño | como hoy |

`401` lleva `WWW-Authenticate: Cookie` (informativo). Todas las rutas de `identidad` y las que leen
la cookie responden con `Cache-Control: no-store`.

## Riesgos
| Categoría | Riesgo | Mitigación |
|---|---|---|
| Seguridad | Fuerza bruta contra un `aprobador` | E17 por usuario y por IP; scrypt; claves de ≥ 12 caracteres |
| Seguridad | CSRF con la cookie | `SameSite=Strict`, cabecera propia y `Origin` (E18) |
| Seguridad | Robo de la base | La base guarda solo hashes: scrypt para las claves y SHA-256 para los ids de sesión |
| Seguridad | Fuerza bruta por IP detrás de un proxy | Todos comparten una IP y 20 fallos bloquean a todos. Se documenta y se deja como límite |
| Rendimiento | Una ráfaga de ingresos con scrypt | Semáforo de 4 y cálculo en un hilo: el resto de la API no se frena |
| Técnico | Safari antiguo rechaza cookies `Secure` en `http://localhost` | Se documenta: en desarrollo, Chrome o Firefox, o detrás de HTTPS |
| Técnico | Romper despliegues que usan el token | La app arranca igual y avisa (D-02). El README lo explica. Un cambio de esta escala se anota en el PR |
| Mantenibilidad | 9 rutas cambian a la vez | Una prueba recorre las rutas y exige `401` sin sesión, `403` para `lector` donde se escribe y `401` para el Bearer de administración |

## Validación
- **Unitarias**, con un almacén en memoria y un reloj falso; ninguna toca Postgres:
  - un escenario por cada E de la spec;
  - CSRF con `Origin` ajeno o sin cabecera;
  - `429` exacto al sexto intento;
  - una cookie con otra forma se rechaza sin consultar la base;
  - un rol bajado da `403` en el pedido siguiente;
  - desactivar una cuenta da `401` aunque tenga una sesión abierta;
  - en ningún log de las pruebas aparecen la clave, el hash ni el id de sesión (RF-03).
- **Integración** contra Postgres:
  - la migración es idempotente;
  - los `CHECK` de usuario y rol;
  - la sentencia de validación con los dos vencimientos;
  - `ON DELETE CASCADE`.
- **Frontend** (`node --test`): `identidad.ts` resuelve qué pantalla mostrar ante `200`, `401` y
  `403`, y pone la cabecera CSRF solo en escrituras.
- **Manual** con la imagen endurecida y el compose:
  - crear un `aprobador` y un `lector` con `docker exec -it … python -m app.identidad`;
  - entrar con cada uno y comprobar en el navegador qué ve cada rol;
  - decidir una solicitud y verificar la columna y el log;
  - el `lector` recibe `403` al decidir con `curl`;
  - un `POST` desde otra página de `localhost` (otro puerto) no decide;
  - 6 claves erróneas dan `429`;
  - con el token viejo en el entorno, aparece el aviso;
  - ningún secreto de los anteriores aparece con `docker logs`.
