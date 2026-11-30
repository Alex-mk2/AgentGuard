# SPEC-0008 — Despliegue con red aislada

> Estado: **aprobada** (decisiones D-01 a D-03) · Autor: Alex · Fecha: 2026-11-29
> Etapa 1 de la [hoja de ruta](../hoja-de-ruta.md). Convierte en algo verificable el supuesto de
> SPEC-0004: «el runtime del agente solo alcanza a AgentGuard por la red».

## Objetivo
Los 5 módulos protegen lo que pasa **por** AgentGuard. Si el runtime del agente tiene salida
directa a Internet, una inyección le basta con pedirle al modelo un `fetch` propio y el control de
egresos, el DLP y la contención no se enteran. Hoy eso es un supuesto escrito en una spec; nada lo
demuestra ni lo comprueba.

Esta spec entrega un despliegue de ejemplo donde **la red** impone el supuesto, y una verificación
automática en el CI que falla si deja de cumplirse.

```
            red «agente» (internal: sin Internet, sin DNS externo)
  ┌────────────┐                 ┌─────────────┐   red «salida»    ┌──────────┐
  │  agente    │──── HTTP ──────▶│ AgentGuard  │──────────────────▶│ Internet │
  │ (runtime)  │                 │  (app)      │  (allowlist, DLP) └──────────┘
  └────────────┘                 └──────┬──────┘
        ✗ Internet, ✗ db                │ red «datos» (internal)
                                        ▼
                                   ┌─────────┐
                                   │   db    │  ✗ Internet
                                   └─────────┘
```

## Historias de usuario

### H1 (P1) — Desplegar un agente que solo puede salir por AgentGuard
Como quien despliega un agente, quiero un compose de ejemplo que lo deje encerrado, para no tener
que diseñar la red yo.

- **E1.** Un archivo de compose propio del despliegue aislado (no cambia el `docker-compose.yml`
  de desarrollo) con tres servicios: `agente`, `app` (AgentGuard, la misma imagen) y `db`.
- **E2.** Tres redes:
  - `agente`, `internal: true` y sin IP del bridge en el host
    (`com.docker.network.bridge.inhibit_ipv4`): une al agente con AgentGuard. Ni Internet, ni el
    host, ni DNS externo. `internal` solo no basta: el host conserva una IP en el bridge y el agente
    alcanza por ella cualquier servicio del host que escuche en `0.0.0.0` (comprobado con 29.8).
  - `datos`, igual que `agente`: une a AgentGuard con Postgres. El agente no está en ella.
  - `salida`: red normal, solo AgentGuard. Es la única con ruta a Internet.
- **E3.** El agente llega a AgentGuard por nombre (`http://agentguard:8000`), con su token de
  agente, por REST o MCP (SPEC-0007). Es la única dirección que tiene.
- **E4.** AgentGuard conserva su endurecimiento (SPEC-0003 E17: solo lectura, sin capabilities,
  `no-new-privileges`) y publica el dashboard solo en `127.0.0.1` del host, igual que hoy.
- **E5.** El contenedor del agente también va endurecido (solo lectura, sin capabilities,
  `no-new-privileges`, usuario no root): `NET_RAW` o `NET_ADMIN` le permitirían intentar tocar la
  red por debajo.

### H2 (P1) — Saber que el aislamiento se cumple, no suponerlo
Como quien mantiene AgentGuard, quiero que el CI compruebe el aislamiento, para que un cambio en el
compose no lo rompa en silencio.

- **E6.** Desde el contenedor del agente, la verificación comprueba que:
  1. `http://agentguard:8000/api/v1/health` responde `200`;
  2. resolver un nombre público (`example.com`) **falla** (sin exfiltración por DNS);
  3. conectar por TCP a una IP pública (p. ej. `1.1.1.1:443`) **falla**;
  4. conectar a la IP de metadatos de nube (`169.254.169.254:80`) **falla**;
  5. conectar a `db:5432` **falla** (ni resuelve: no comparten red);
  6. un servicio del host que escucha en `0.0.0.0` no responde ni por la IP que tendría el
     gateway de la red `agente` ni por `host.docker.internal`.
- **E7.** Desde AgentGuard, sí hay salida (resolver un nombre público): el aislamiento no puede
  pasar la prueba solo porque el CI no tiene red.
- **E8.** La verificación corre en la capa `imagen` del CI, con la imagen recién construida.
  Cualquier punto de E6 o E7 que no se cumpla falla el job.

### H3 (P2) — Entender por qué y cómo adaptarlo
- **E9.** El README tiene una sección «Despliegue con red aislada»: qué protege, cómo levantarlo,
  cómo cambiar el agente de ejemplo por uno propio y qué **no** cubre (ver Supuestos).
- **E10.** El supuesto de SPEC-0004 enlaza a esta spec.

## Requisitos funcionales
- **RF-01.** Sin cambios en el código de `backend/` ni `frontend/`: es despliegue, documentación y CI.
- **RF-02.** Las imágenes de terceros nuevas van fijadas por digest (como la base distroless) y
  Dependabot las actualiza.
- **RF-03.** Ningún secreto en el compose: los tokens y secretos van por `.env` o por
  `<VARIABLE>_FILE` (fix/entorno-secretos). En el CI se generan al azar en cada corrida.
- **RF-04.** La verificación no depende de herramientas dentro de la imagen de AgentGuard que la
  imagen distroless no tiene (sin `sh`, `curl` ni `nslookup`): se usa `python` en AgentGuard y lo
  que traiga el contenedor del agente.
- **RF-05.** Lo que se comprueba es la propiedad de red, no el comportamiento del agente: el agente
  de ejemplo puede ser un contenedor mínimo.
- **RF-06.** Requiere Docker Engine ≥ 28 (`inhibit_ipv4`). Con uno más antiguo la opción no existe;
  la verificación lo revisa al empezar y, de todos modos, E6.6 fallaría.

## Casos borde
- **DNS como canal:** si el DNS embebido de Docker reenviara consultas externas, el agente podría
  exfiltrar codificando datos en nombres (`<dato>.atacante.example`). Docker ≥ 26 no las reenvía
  en redes `internal` (comprobado con 29.8: `example.com` no resuelve). E6.2 lo vigila.
- **Puerto publicado del agente:** si alguien le agrega `ports:` al agente, sigue sin salida (lo
  publicado es entrada). Se documenta que no hace falta.
- **El agente en dos redes:** sumar al agente a `salida` rompe el aislamiento; E6 lo detecta.
- **IPv6:** las redes no lo habilitan; si un host lo activa por defecto, E6.3 se repite con una
  IPv6 pública solo si la red tiene IPv6.
- **El agente apunta a `localhost`:** dentro de su contenedor `localhost` es él mismo; el ejemplo
  usa el nombre del servicio.
- **AgentGuard caído:** el agente no tiene ninguna otra salida; falla cerrado.

## Criterios de éxito
- `docker compose -f <archivo aislado> up` levanta los tres servicios sanos en local.
- Las 6 comprobaciones de E6 y la de E7 pasan en el CI y fallan si el agente se suma a la red
  `salida` (probado a mano una vez).
- Un agente real conectado por MCP desde la red `agente` lista y ejecuta herramientas (lo cubre la
  prueba manual de SPEC-0007 T16 si se hace con este despliegue).
- Las 5 capas en verde.

## Supuestos
- El aislamiento lo da Docker en un solo host. En Kubernetes el equivalente es una
  `NetworkPolicy` de egreso; en la nube, grupos de seguridad. Se nombran en el README, sin
  manifiestos.
- **Fuera de esta spec:** que el agente no ejecute código arbitrario dentro de su contenedor
  (sandbox, SPEC-0005 D-03); limitar la salida del propio AgentGuard con un firewall o proxy
  externo (ya la limita la allowlist de SPEC-0004); un agente de referencia con LLM (hoja de ruta,
  6); Kubernetes y nube.

## Decisiones (D-01 a D-03, antes preguntas abiertas; aprobadas por Alex el 2026-11-30)
- **D-01 — ¿Qué corre en el contenedor `agente`?**
  → **Un contenedor mínimo con `curl` fijado por digest** (`curlimages/curl`, usuario
  no root) que solo sirve para las comprobaciones y como lugar donde poner el runtime propio. El
  agente real con LLM es la spec 6 de la hoja de ruta. Alternativa: un cliente MCP de ejemplo en
  Python, que adelanta trabajo de la spec 6 pero agrega código que mantener.
- **D-02 — ¿Postgres también en red interna?**
  → **Sí** (red `datos`, E2). La base no necesita Internet y así el agente no la
  alcanza ni por error. El dashboard sigue en el puerto del host; la base no se publica en este
  despliegue.
- **D-03 — ¿Dónde vive y cómo se relaciona con el compose de desarrollo?**
  → **`despliegue/red-aislada/compose.yml`, autocontenido**, con la configuración de
  `config/` montada igual que el override de ejemplo. Duplica unas líneas del servicio `app`, pero
  no arriesga el compose de desarrollo ni obliga a combinar archivos (`-f a -f b`), donde un
  override mal puesto podría dejar al agente en la red por defecto.
