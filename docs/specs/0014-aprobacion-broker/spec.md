# SPEC-0014 — Aprobación verificada por el broker

> Estado: **aprobada** (decisiones D-01 a D-03; P-1 y P-2 resueltas con la propuesta) · Autor:
> Alex · Fecha: 2026-12-07
> [Hoja de ruta](../hoja-de-ruta.md), «Para más adelante». Cierra el riesgo residual que
> [SPEC-0010](../0010-broker-aparte/spec.md) aceptó en «Qué protege y qué no»: un proceso principal
> comprometido puede *usar* las acciones sin aprobación.

## Objetivo
Desde SPEC-0010, las credenciales viven solo en el broker, y un proceso principal comprometido no
puede leerlas. Pero sí puede **usarlas**: la contención (SPEC-0005) y la aprobación humana
(SPEC-0006) corren en el proceso principal, así que quien lo controle le pide al broker cualquier
acción configurada, con parámetros válidos, sin que nadie la apruebe.

No basta con mover el boleto al broker. Hoy todo lo que prueba una aprobación (la solicitud, la
decisión y el boleto) se escribe en Postgres desde el proceso principal: si este está comprometido,
puede marcar «aprobada» lo que quiera. Para que el broker verifique por su cuenta, la aprobación
tiene que llevar algo que el proceso principal **no pueda fabricar**.

Esta spec agrega ese algo: **la firma de la persona que aprueba**, hecha con una *passkey*
(WebAuthn) sobre la acción exacta. La clave privada vive en el dispositivo de la persona y la
clave pública, en la configuración del broker. El broker ejecuta una acción `aprobacion: siempre`
solo si recibe una firma válida, de un aprobador que él conoce, sobre esa misma acción con esos
mismos parámetros, y no usada antes.

### Qué protege y qué no
- **Protege contra un proceso principal comprometido que actúa solo.** Sin la firma de una persona,
  el broker niega toda acción `siempre`. No importa lo que diga la base.
- **Protege contra el reuso.** Una firma vale una vez, para una acción y unos parámetros exactos, y
  vence.
- **No protege las acciones `si_contaminada` ni `nunca`** (D-02). Saber si una sesión está
  contaminada depende de la contención, que vive en el proceso principal; el broker no tiene cómo
  verificarlo. Lo irreversible debe declararse `siempre`.
- **No protege contra un engaño en vivo.** Un proceso principal comprometido sirve el frontend:
  puede mostrarle a la persona unos parámetros y pedirle la firma sobre otros. Para eso necesita
  que una persona esté aprobando algo en ese momento, y queda la firma con su usuario en el log del
  broker. Queda como riesgo residual explícito.

## Historias de usuario

### H1 (P1) — El broker no ejecuta lo irreversible sin una persona
Como responsable de seguridad, quiero que el broker exija la firma de una persona para las acciones
`aprobacion: siempre`, para que comprometer el proceso principal no baste para usarlas.

- **E1.** Con `APROBADORES_CONFIG` definido en el broker, toda acción `aprobacion: siempre` de
  **su** `SECRETOS_CONFIG` exige una aprobación firmada en el pedido. Sin ella, o con una que no
  verifica, responde `403` con `codigo: "aprobacion"`, no envía nada y lo registra en su auditoría.
- **E2.** El broker verifica, con su propia configuración y sin consultar al proceso principal:
  1. que la credencial está en `APROBADORES_CONFIG` y su aprobador está activo;
  2. que la firma corresponde a esa clave pública (ES256, EdDSA o RS256);
  3. que el desafío firmado es la huella de **esta** acción, este agente y estos parámetros ya
     validados, más el id de la solicitud y su vencimiento;
  4. que el origen y el `rpId` son los configurados, y que la persona estuvo presente y verificada
     (banderas UP y UV);
  5. que no venció y que esa solicitud no se usó antes.
- **E3.** Las acciones `si_contaminada` y `nunca` siguen igual que hoy: el broker no exige firma
  (D-02).
- **E4.** Sin `APROBADORES_CONFIG`, el broker se comporta como hoy, y lo informa en su `/estado` y
  en su log al arrancar («aprobación no verificada por el broker») (P-1). Con un archivo inválido,
  niega toda acción `siempre`: falla cerrado.

### H2 (P1) — Aprobar sigue siendo un clic, más la passkey
Como aprobador, quiero aprobar desde el mismo dashboard, con la passkey de mi equipo, sin copiar
nada a mano.

- **E5.** Un aprobador registra una passkey desde su cuenta en el dashboard. La pantalla le muestra
  su **clave de aprobación** (id de la credencial, algoritmo y clave pública) en un bloque para
  copiar. El proceso principal guarda la credencial en la base solo para ofrecerla al firmar: la
  copia en la base no vale para el broker.
- **E6.** El operador agrega esa clave a `APROBADORES_CONFIG` del broker (un archivo montado solo
  en el broker), con el usuario del aprobador. El cambio vale al reiniciar el broker (D-03).
- **E7.** Al aprobar una solicitud de una acción `siempre` con la verificación activa, el navegador
  pide la passkey. El desafío lo calcula el proceso principal desde la solicitud, y lo vuelve a
  calcular el broker al ejecutar. La solicitud queda aprobada solo con la firma; negar no la pide.
- **E8.** Si la persona cancela la passkey, o su credencial no está en el broker, la solicitud
  sigue pendiente y la pantalla dice por qué, sin mostrar detalles de la firma.

### H3 (P1) — Para el agente nada cambia
Como responsable de un agente, quiero que el flujo de aprobación (SPEC-0006) y el de MCP (SPEC-0007)
sigan igual.

- **E9.** El agente sigue viendo `202`, decide una persona y reintenta con `X-AgentGuard-Aprobacion`
  (REST) o con la misma llamada (MCP, por huella). El proceso principal guarda la firma junto a la
  solicitud y la manda al broker en el pedido de ejecución.
- **E10.** El boleto del proceso principal se sigue exigiendo igual. La firma se suma: hacen falta
  los dos.
- **E11.** El modo integrado (SPEC-0010 D-02) no cambia: no hay un proceso aparte que verifique.

### H4 (P2) — Se ve qué está protegido
- **E12.** `GET /api/v1/secretos/estado` y la pantalla del broker muestran si la aprobación está
  verificada por el broker, cuántos aprobadores conoce y qué acciones `siempre` cubre. Nunca las
  claves.
- **E13.** El log de auditoría del broker registra, por cada acción `siempre`, el aprobador que
  firmó (su usuario) o el motivo del rechazo (`sin-firma`, `credencial`, `firma`, `desafio`,
  `vencida`, `usada`).

## Casos borde
- **Reintento doble con la misma firma:** la segunda vez es `403` (`usada`), aunque el boleto del
  proceso principal también se hubiera aceptado. El registro de usadas vive en memoria del broker
  (un solo worker, SPEC-0010).
- **Reinicio del broker dentro del vencimiento:** pierde el registro de usadas, así que una firma
  todavía vigente podría usarse una segunda vez. El vencimiento la acota a `minutos_boleto` (5 por
  defecto). Riesgo aceptado (ver D-03).
- **El broker y el proceso principal tienen configuraciones distintas** (una acción es `siempre`
  solo en el broker): el broker exige la firma igual y la acción da `403`. Manda la configuración
  del broker.
- **Parámetros alterados entre la aprobación y la ejecución:** cambia el desafío y la firma no
  verifica (`desafio`).
- **Aprobador quitado de `APROBADORES_CONFIG` con firmas vigentes:** al reiniciar el broker, sus
  firmas dejan de valer.
- **Reloj:** el vencimiento lo compara el broker con su propio reloj, con 30 s de tolerancia.
- **Navegador sin WebAuthn o sin contexto seguro** (ni HTTPS ni `localhost`): no puede aprobar
  acciones `siempre` con la verificación activa; la pantalla lo dice.
- **Firma enorme o malformada:** límites de tamaño en el modelo; `422` sin reflejar el valor.

## Requisitos funcionales
- **RF-01.** La verificación vive en el broker y no consulta la base ni al proceso principal.
- **RF-02.** `APROBADORES_CONFIG` es un archivo de solo lectura para el broker que el contenedor
  `app` no monta. Una verificación de la capa `imagen` lo comprueba en la red aislada.
- **RF-03.** El desafío es el SHA-256 del JSON canónico de `{accion, agente, parametros, solicitud,
  vence}`, con la misma canonicalización que la huella de SPEC-0006. Lo calculan el proceso
  principal (para pedir la firma) y el broker (para verificarla) con la misma función; una prueba
  fija un vector. El navegador no lo calcula: servido por un proceso comprometido, no agregaría
  garantía.
- **RF-04.** La verificación es determinista y no usa red. Se aceptan ES256, EdDSA y RS256 (Windows
  Hello usa RS256). Sin attestation: la confianza la da el archivo del broker.
- **RF-05.** Ninguna respuesta ni log trae la firma, el `authenticatorData` ni el `clientDataJSON`.
- **RF-06.** Las pruebas unitarias firman con claves generadas en la prueba (sin navegador ni
  autenticador real), con al menos un caso por motivo de rechazo de E13.

## Criterios de éxito
- Con la verificación activa, un pedido directo al broker de una acción `siempre` sin firma, con
  una firma de otra acción, vencida o ya usada, da `403` en el 100 % de los casos de prueba. Se
  incluye uno que simula el proceso principal comprometido: base con la solicitud «aprobada» y
  boleto válido, sin firma.
- El flujo completo con una passkey real (Windows Hello) aprueba y ejecuta una acción `siempre` en
  la red aislada (prueba manual con Alex).
- La verificación suma menos de 5 ms (p50) por acción `siempre`.
- Sin `APROBADORES_CONFIG`, las pruebas de SPEC-0006, SPEC-0007 y SPEC-0010 pasan sin cambios.
- Las 5 capas en verde.

## Supuestos
- El dashboard se usa por `localhost` o por HTTPS (WebAuthn exige contexto seguro).
- Los aprobadores tienen un autenticador de plataforma o una llave de seguridad.
- El broker sigue con un solo worker (el registro de usadas vive en memoria).

## Fuera de alcance
- Llevar la contención al broker o verificar `si_contaminada` (D-02).
- Mostrarle a la persona lo que firma fuera del frontend (por ejemplo, en el autenticador o en una
  página servida por el broker). Sería lo que cierra el engaño en vivo; queda en la hoja de ruta.
- Aprobación de a dos (dos firmas): la estructura lo permitiría, pero va en otra spec.
- Recargar `APROBADORES_CONFIG` sin reiniciar el broker.
- Reemplazar la clave del login por passkeys (SPEC-0009 sigue igual).

## Decisiones
- **D-01 — La aprobación se prueba con una firma WebAuthn, verificada por el broker.** El proceso
  principal no tiene la clave privada (vive en el autenticador) ni puede agregar claves públicas
  (viven en un archivo del broker). Se descartaron:
  - *que el broker lea la aprobación de Postgres:* el proceso principal escribe esa tabla;
  - *un HMAC compartido entre el dashboard y el broker:* la clave estaría en el proceso principal;
  - *una pantalla de aprobación servida por el broker:* le da al broker rutas para personas y una
    superficie que SPEC-0010 E1 evitó a propósito, y obliga a usar dos dashboards.

  Costo: una dependencia nueva, `cryptography`, para verificar las firmas. Se prefirió a escribir la
  criptografía a mano; está mantenida y pasa por `pip-audit`.
- **D-02 — El broker verifica solo `aprobacion: siempre`.** Es lo que el broker sabe por su cuenta
  (está en su `SECRETOS_CONFIG`). `si_contaminada` depende del estado de la sesión, que vive en el
  proceso principal: exigir firma en toda acción con efecto obligaría a aprobar a mano cada acción
  de una sesión limpia. Recomendación de uso: lo irreversible va `siempre`.
- **D-03 — Usadas en memoria y claves al reiniciar.** El broker no tiene base (SPEC-0010 E1).
  Persistir las usadas exigiría un volumen con escritura en un contenedor de solo lectura. El
  vencimiento corto acota el reuso tras un reinicio.

## Preguntas resueltas (Alex, 2026-12-07: «acepto recomendaciones»)
- **P-1. ¿La verificación es opcional u obligatoria?** **Opcional**, activa con
  `APROBADORES_CONFIG`, con aviso en `/estado` y en el log cuando falta. Así no rompe los
  despliegues actuales ni `verificar.sh`. La alternativa, obligatoria en modo broker aparte, sigue
  la regla de fallar cerrado, pero obliga a registrar una passkey antes de usar cualquier acción
  `siempre`.
- **P-2. ¿El compose de la red aislada la trae activa?** **No** por defecto, y un
  `aprobadores.yml` de ejemplo más un caso en `verificar.sh` que, con el archivo montado, compruebe
  que un pedido directo al broker sin firma da `403`.
- **El engaño en vivo** queda para después, en la hoja de ruta («Lo que se firma, visto fuera del
  frontend»).
