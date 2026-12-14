# SPEC-0023 — Historial de auditoría

> Estado: **aprobada** (2026-12-14, P-1 A, P-2 A, P-3 A) · Autor: Alex · Fecha: 2026-12-14
> Retoma lo que [SPEC-0003](../0003-secret-broker/spec.md) dejó para después (D-03: «auditoría en el
> log estructurado por ahora»).

## Objetivo
Que quien opera AgentGuard pueda responder **qué pidió cada agente, qué se le permitió o negó y
quién lo decidió**, también días después y tras reemplazar los contenedores, sin buscar en logs.

El historial es para **mirar**: no participa en ninguna decisión de seguridad.

## Situación actual
El proceso principal escribe una línea JSON por evento en el log del contenedor, desde el broker de
acciones, los egresos, la contención, la aprobación y el servidor MCP; identidad escribe los
ingresos en texto. Al recrear el contenedor esas líneas se pierden. En la base solo quedan las
solicitudes de aprobación y las sesiones abiertas, así que no hay registro de las acciones que no
pidieron aprobación, de los bloqueos ni de los ingresos.

## Historias de usuario

### H1 (P1) — Queda constancia
- **E1.** Cada evento de auditoría que hoy se escribe en el log del proceso principal queda además
  guardado en la base: acciones con su resultado, salidas y bloqueos de egreso y DLP, contención
  (sesiones abiertas, contaminadas, cerradas y negaciones), aprobaciones, llamadas MCP e ingresos
  de personas (correctos, fallidos y bloqueados). Los repetidos se agrupan (RF-06).
- **E2.** Cada registro dice cuándo, de qué parte salió, qué resultado tuvo y, según el evento,
  agente, acción o destino, sesión abreviada, solicitud y persona.
- **E3.** El historial sobrevive a reiniciar y a recrear los contenedores.
- **E4.** El log sigue igual que hoy: quien lo recoge con otra herramienta no tiene que cambiar nada.

### H2 (P1) — Consultarlo
- **E5.** Una persona con sesión (`lector` o `aprobador`) ve en el dashboard los eventos del más
  nuevo al más antiguo, por páginas.
- **E6.** Puede filtrar por agente, parte, resultado y rango de fechas, y combinar los filtros.
- **E6b.** En una fila agrupada puede desplegar las horas de cada repetición.
- **E7.** Desde un evento de aprobación puede ver los demás eventos de esa solicitud; desde uno de
  una sesión, los de esa sesión.
- **E8.** El historial no se puede editar ni borrar desde el dashboard ni desde la API.

### H3 (P2) — Cambios de cuentas
- **E9.** Las altas, bajas y cambios de rol o de clave hechos por la línea de comandos quedan en el
  historial, sin la clave.

## Requisitos funcionales
- **RF-01.** Se guarda **exactamente lo que ya va al log**: nunca parámetros, cuerpos, cabeceras,
  secretos, boletos completos ni ids de sesión completos.
- **RF-02.** Lo que viene del agente (un id de acción que no existe, un host bloqueado, el nombre de
  una herramienta) es entrada hostil: se recorta a un largo máximo, sin caracteres invisibles ni de
  control, y la pantalla lo muestra como texto.
- **RF-03.** Guardar un evento no cambia la respuesta al agente: ni el código, ni el cuerpo, ni la
  decisión (ver P-1 para cuando no se puede guardar).
- **RF-04.** Las rutas de consulta exigen sesión; el token de un agente no sirve. No hay ruta MCP
  ni herramienta que lea el historial: un agente no puede saber qué se vio de él.
- **RF-05.** Los eventos más antiguos que la retención se borran solos (ver P-2). Es el único
  borrado.
- **RF-06.** La base no crece sin límite, sin que una avalancha pueda ocultar nada:
  - **Una por una, siempre:** las ejecuciones (se intentó el envío), la vida de cada solicitud de
    aprobación, los ingresos correctos y los cambios de cuentas.
  - **Agrupado:** todo lo demás que se repita igual (mismos datos salvo la hora) dentro de un
    minuto. La primera vez se guarda al momento; las repeticiones suman en una segunda fila con su
    contador y **la hora exacta de cada una**.
  - **Máximo de horas:** 6.000 por agente y por minuto. Pasado ese máximo, la fila conserva el
    contador, la primera hora y la última.
  - **«Otros»:** pasados 100 eventos agrupables distintos de un agente en un minuto, el resto se
    cuenta en una fila por parte y resultado, sin destino ni sesión. Los ingresos fallidos y
    bloqueados comparten ese mismo tope.
- **RF-07.** El dashboard dice si el historial está guardando y cuántos eventos no pudo guardar.

## Casos borde
- Base caída → el evento sale por el log como hoy y se cuenta como no guardado (P-1).
- Base que vuelve → se sigue guardando sin reiniciar; lo perdido no se reconstruye.
- Un agente que provoca muchos eventos → sus repeticiones se agrupan (RF-06) y lo que ejecuta
  sigue quedando una por una. Los límites por minuto que ya existen no bastan para acotar la base:
  cada rechazo, incluido el propio `429`, también escribe su línea.
- El proceso muere de golpe → se pierden los contadores del minuto en curso y lo que estaba por
  guardar; la primera vez de cada evento ya estaba guardada y el log tiene todas (riesgo aceptado).
- Dos eventos en el mismo instante → la paginación no los repite ni los salta.
- Filtros sin resultados → lista vacía, sin error.
- Texto de un agente con HTML o saltos de línea → un solo registro, mostrado como texto.
- Apagado ordenado con eventos sin guardar → se intentan guardar antes de salir.

## Fuera de alcance
- **El log propio del broker** (ejecuciones, firmas y registro de passkeys): sigue en su log (P-3).
- **Historial de análisis de la Tríada** (SPEC-0002 D-03): guarda manifiestos, que revelan la
  arquitectura interna; va en su propia spec.
- **A prueba de manipulación** (firma o cadena de hashes, copia a otro sistema): quien controla la
  base o el proceso principal puede alterar el historial. Para evidencia fuerte hay que sacar el
  log a un sistema aparte.
- Exportar, alertas sobre el historial, gráficos y búsqueda de texto libre.
- Eventos anteriores a esta spec: no se importan.

## Criterios de éxito
- **CE-1.** Cada línea de auditoría del proceso principal queda representada, en su propia fila o
  contada en una agrupada: se comprueba en las pruebas de cada parte.
- **CE-2.** Tras recrear `app`, los eventos anteriores siguen en la pantalla.
- **CE-3.** Una acción tarda como mucho 5 ms más (mediana) con el historial que sin él, con Postgres
  local.
- **CE-4.** Con 100.000 eventos, la primera página con filtros responde en menos de 1 s.
- **CE-5.** La batería de ataques completa deja 0 secretos en el historial.
- **CE-6.** Las pruebas actuales pasan y las líneas del log no cambian.
- **CE-7.** Tras una avalancha de rechazos de un agente, lo que ese agente ejecuta en el mismo
  minuto queda registrado.

## Supuestos
- Una sola instancia de AgentGuard y la base que ya existe; sin servicios nuevos.
- Ver el historial no pide un rol nuevo: basta `lector`.

## Decisiones (aprobadas por Alex el 2026-12-14: la opción A de las tres)
- **P-1. Si el evento no se puede guardar, ¿qué pasa con la acción?**
  - **A (propuesta): sigue su curso.** El evento queda en el log y se cuenta como no guardado. Con
    la base caída, las acciones ya responden `503` por la contención (SPEC-0017), así que la
    ventana es chica.
  - **B: sin registro no se ejecuta.** Garantía más fuerte, pero cada acción espera a la escritura
    y una falla del historial detiene a los agentes.
- **P-2. ¿Cuánto se conserva?**
  - **A (propuesta): 90 días**, configurable, con borrado automático.
  - **B: para siempre**, y quien opera limpia la base a mano.
- **P-3. ¿Entra el log del broker?**
  - **A (propuesta): no.** El principal ya registra cada acción que le pide y quién aprobó. El
    broker no toca la base (SPEC-0010) y no conviene abrirle ese camino.
  - **B: sí**, con un canal nuevo para que el broker entregue sus eventos. Agrega las firmas
    rechazadas y agranda la spec.
