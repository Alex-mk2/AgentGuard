# SPEC-0021 — Plan

> Estado: **aprobado** (2026-12-11) · Autor: Alex · Fecha: 2026-12-11 · [Spec](spec.md)

## Contexto técnico
- El aviso (SPEC-0006 E13) lo arma `Puerta._notificar` en `app/aprobacion/puerta.py` y lo manda la
  acción del broker que nombra `notificar`. Hoy termina en «apruébala o niégala en
  /modulos/aprobacion.» y nombra la solicitud por `id[:8]`.
- `ConfiguracionAprobacion` (`app/aprobacion/config.py`) es un modelo `extra="forbid"`; una clave
  inválida deja la puerta sin configurar y nada se ejecuta.
- `GET /aprobacion/solicitudes` devuelve **todas las pendientes** y las **50 últimas decididas**
  (`DECIDIDAS_A_MOSTRAR`). Con eso basta para E3 y E4: no hace falta ruta nueva.
- El frontend elige la página por `window.location.pathname` (`rutas.ts`). `App.tsx` muestra
  `Ingreso` sin cambiar la URL y, al entrar, `comprobar()` vuelve a pintar el dashboard en esa misma
  dirección: **E2 ya se cumple** (se comprueba a mano y en el plan de validación, no se cambia).
- El servidor entrega `index.html` en cualquier ruta que no sea de la API (`core/web.py`); la
  query no es parte de la ruta, así que `/modulos/aprobacion?solicitud=…` ya carga la página.
- Un módulo no importa el interior de otro: `aprobacion` no puede usar `es_local` de `opinion`.

## Estructura
```
backend/
  app/aprobacion/config.py     # `url_dashboard` y su validación
  app/aprobacion/puerta.py     # el enlace en el aviso; `enlace_aviso` en `/estado`
  tests/test_spec0021_aviso.py # NUEVO: config, aviso, estado, ruta con query
config/aprobacion.ejemplo.json # `url_dashboard` de ejemplo
frontend/src/
  aprobacion.ts                # lógica pura: leer el parámetro, buscar, mensajes
  aprobacion.test.ts           # E2–E5
  paginas/Aprobacion.tsx       # resaltar, desplazar y avisar
  estilos.css                  # `.resaltada`
```
No se toca la API (rutas, modelos de decisión), `identidad`, `firma`, el broker ni `App.tsx`.

## Decisiones del plan

### P-01. El enlace lo arma la puerta; el modelo solo guarda la base
`url_dashboard` queda en `ConfiguracionAprobacion` ya normalizada (sin barra final). `_notificar` agrega
al final ` Ábrela: <url>/modulos/aprobacion?solicitud=<prefijo>` y no cambia nada más del texto (E1,
CE-1). El enlace va **sin punto final** (muchos clientes lo incluyen en el vínculo). Antes de usarlo,
la puerta comprueba que el prefijo cumpla `^[A-Za-z0-9_-]{8}$` (RF-02); si no, el aviso sale sin
enlace. Los ids salen de `token_urlsafe`, así que siempre cumple: es una guarda, no un caso real.

### P-02. Validación propia, sin importar `opinion`
`url_dashboard` se valida en `config.py` con `urlsplit`: `https` con cualquier host; `http` solo para
`localhost`, una IP privada, de loopback o link-local, o un nombre de una sola etiqueta (la regla de
SPEC-0010 y SPEC-0013). Sin usuario, contraseña, query ni fragmento; solo ASCII imprimible, sin
espacios y de hasta 200 caracteres (el texto del aviso es de una sola línea y el `max_largo` de la
acción lo acota). Los errores no repiten el valor.
*Costo:* unas diez líneas repiten `es_local` de `opinion`.
*Descartado:* moverlo a `core` para compartirlo: toca tres módulos y SPEC-0021 no es donde se arregla.

### P-03. La búsqueda es del frontend y sobre lo que ya llega
No hay ruta ni consulta nueva (RF-03). `buscarSolicitud(solicitudes, prefijo)` compara el prefijo con el
inicio de cada id de la lista y devuelve una de cuatro formas: `pendiente`, `cerrada`, `ambigua` o
`ninguna`. La ambigüedad se mide sobre toda la lista, no solo sobre las pendientes.
Una solicitud decidida hace más de 50 decisiones ya no está en la lista: se trata como `ninguna`, con un
texto que lo dice («ya no aparece en la bandeja: solo se muestran las 50 últimas decididas»). Es el mismo
límite que hoy tiene la pantalla; subirlo es otra decisión.

### P-04. El parámetro se lee una vez, se valida y nunca se escribe como HTML
`leerEnlace(search)` usa `URLSearchParams`, toma solo `solicitud`, exige el patrón de RF-02 y devuelve
el prefijo o `invalido` (un valor repetido o con otra forma es inválido). React escribe todo como texto;
**el valor recibido no aparece en ningún mensaje** (E5, RF-04): los mensajes salen de la solicitud que
se encontró, nunca del parámetro.
La pantalla guarda el prefijo con `useState` al montar y lo **deriva** en cada render contra la lista.
Así, tras decidir y recargar la lista, la tarjeta pasa sola a «ya decidida por …» sin estado extra.

### P-05. Resaltar, desplazar y enfocar una sola vez
Cuando la tarjeta de una solicitud `pendiente` aparece resaltada, un efecto la desplaza a la vista
(`scrollIntoView` con `block: "center"`) y le da el foco (`tabIndex={-1}`), para que lectores de pantalla
la anuncien. El efecto depende solo de `resaltada` y la tarjeta sigue montada entre cargas: «Actualizar»
o recargar la lista tras una decisión no vuelven a mover la pantalla. La tarjeta lleva la clase `resaltada` (borde y fondo con las variables del tema; sin
depender solo del color: también el rótulo «Es la del aviso»). Respeta `prefers-reduced-motion` (sin
desplazamiento suave).
- `cerrada` (E4): un `<p className="aviso" role="status">` sobre la bandeja con su estado, la hora y
  quién decidió, sacados de la solicitud (`nombreEstado`, `horaDe`, `decidida_por`).
- `ambigua` e `invalida`/`ninguna` (E3, E5): un aviso breve y fijo, sin eco del valor.

### P-06. `/estado` informa solo si hay enlace
`estado()` agrega `"enlace_aviso": self.config.url_dashboard is not None` (RF-05). **Nunca la URL**: el
estado lo ve cualquier persona con sesión y la dirección es dato de despliegue. La pantalla agrega
«, con enlace» a la línea de avisos. El tipo `EstadoAprobacion` lo declara opcional, por si la API es
anterior al frontend.

### P-07. Nada cambia en lo que decide
`decidir`, `Depends(aprobador)`, CSRF, la firma del broker y las rutas siguen exactamente igual
(RF-03, CE-3). El enlace solo cambia qué se ve al abrir la página.

## Revisión de las reglas del proyecto
- **Dependencias en un solo sentido:** sin imports nuevos entre módulos (`aprobacion` sigue
  `→ {agentes, base, inyeccion}`).
- **Entrada hostil:** el único dato externo nuevo es la query del navegador; se valida con un patrón
  cerrado y no se refleja. El log de acceso no registra la query (context.md §2).
- **`Referer`:** el único enlace externo de la pantalla, «Revisar y firmar en el broker», ya lleva
  `rel="noopener noreferrer"`. El prefijo tampoco es un secreto: sin sesión no abre nada.
- **Sin IA** y sin red nueva: el aviso sigue siendo la misma acción del broker, por su misma salida
  (allowlist y DLP). Un enlace a la propia dirección del dashboard no pasa por la allowlist de egreso
  porque es texto, no una petición.
- **Sin excepciones** a las reglas.

## Pruebas
Backend, `tests/test_spec0021_aviso.py` (unitarias, con dobles):
- **Config (RF-01):** válidas (`https://host`, con puerto y ruta, `http://localhost:8000`,
  `http://192.168.1.5`, `http://dashboard`) con la barra final quitada; inválidas (`http` público,
  `ftp`, sin host, con usuario, con query, con fragmento, con espacio, de más de 200) sin que el
  mensaje repita el valor.
- **Aviso (CE-1):** con URL, el texto trae el enlace exacto, termina en él, no contiene el id completo
  ni los parámetros de la solicitud; sin URL, es idéntico al de hoy (cadena exacta).
- **Prefijo anómalo (P-01):** un id que no cumple el patrón sale sin enlace.
- **Estado (RF-05):** `enlace_aviso` verdadero o falso y la URL ausente de la respuesta.
- **API:** con la API de `test_spec0006_api`, un `202` real con `url_dashboard` entrega el aviso con
  el prefijo de esa solicitud.
- **Ruta con query:** `GET /modulos/aprobacion?solicitud=ab12CD34` entrega `index.html`.

Frontend, `aprobacion.test.ts` (lógica pura, `node --test`): `leerEnlace` (sin parámetro, válido,
largo de más o de menos, caracteres fuera del patrón, repetido, mayúsculas y minúsculas distintas);
`buscarSolicitud` (pendiente, cerrada, ambigua, ninguna, lista vacía); el texto de cada caso, sin el
valor recibido; y `esEstado` con y sin `enlace_aviso`.

Las pruebas de SPEC-0006, 0009, 0014 y 0015 corren sin tocarlas (CE-3).

## Guía de validación
1. `ruff`, `mypy`, `bandit`, `pip-audit`, `pytest`, `npm test`, `npm run build`, `npm audit` y gitleaks.
2. **A mano (CE-4)**, junto con la validación T18 de SPEC-0017 para reconstruir el stack una sola vez:
   `url_dashboard` apuntando a `http://localhost:8000`, una solicitud pendiente del agente de demo,
   y abrir `/modulos/aprobacion?solicitud=<prefijo>`:
   - con sesión: la tarjeta aparece resaltada y a la vista;
   - sin sesión: el ingreso, y tras entrar, la tarjeta, en la misma URL;
   - decidida y recargada: dice quién y cuándo;
   - un prefijo inventado y uno con otra forma: aviso breve, sin eco.
   El envío del webhook no se prueba contra un servicio real: la salida solo va a IP públicas y el
   texto lo cubren las pruebas con doble. Si se quiere, Alex lo prueba con un webhook de prueba suyo.

## Riesgos
| Categoría | Riesgo | Respuesta |
|---|---|---|
| Seguridad | Que el enlace pase a valer como credencial | Solo lleva el prefijo; la página sin sesión es el ingreso y la API exige cookie y CSRF (E6). Una prueba fija que el texto no trae el id completo |
| Seguridad | `url_dashboard` mal escrita lleva a un sitio ajeno | La escribe quien despliega; no sale de la configuración. Solo `https` salvo redes locales, sin credenciales ni query |
| Técnico | El aviso supera el `max_largo` de la acción y se pierde | El enlace suma como máximo ~260 caracteres. El aviso falla sin afectar la solicitud (E13) y queda en el log. El ejemplo y el README piden `max_largo` ≥ 1000 |
| Técnico | Con una ruta base (`https://host/agentguard`) la página no enruta | El frontend enruta por `pathname`: la ruta base solo sirve si un proxy la quita. Se documenta |
| UX | Una decidida de hace más de 50 decisiones ya no aparece | Mensaje propio (P-03); es el límite de hoy |
| Mantenibilidad | Diez líneas repetidas de `es_local` | Aceptado y anotado en P-02 |
