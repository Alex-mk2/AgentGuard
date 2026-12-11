# SPEC-0014 — Tareas

> Spec: [spec.md](spec.md) · Plan: [plan.md](plan.md). Se marcan al terminarlas.

## La verificación, aislada (H1; `app/firma` no depende de ningún módulo)
- [x] **T1** `requirements.txt`: `cryptography` fijada a la última versión (P-09); `pip-audit` y
  `bandit` limpios.
- [x] **T2** `app/firma/canonico.py`: `huella()` movida sin cambios desde `aprobacion/huella.py`
  (que pasa a usarla) y `desafio(huella, agente, solicitud, vence)` (P-02). Vector fijo en una
  prueba: la huella de SPEC-0006 no cambia. Depende de T1 solo por el paquete.
- [x] **T3** `app/firma/webauthn.py`: decodificar base64url con topes; verificar una aserción
  (`clientDataJSON` tipo `webauthn.get`, desafío, origen, `crossOrigin`; `authenticatorData`
  rpIdHash, UP y UV; firma sobre `authData ‖ SHA-256(clientData)`) con ES256, EdDSA y RS256, y un
  registro (`webauthn.create`, desafío, origen, SPKI legible y algoritmo que calza) (RF-04, P-06).
  Depende de T1.
- [x] **T4** `app/firma/modelos.py` (`FirmaAprobacion` con topes, `EstadoVerificacion`) y
  `app/firma/aprobadores.py` (`ConfiguracionAprobadores`, `cargar`, validación completa, P-07).
  Depende de T3.
- [x] **T5** `app/firma/verificador.py`: `Verificador.verificar(firma, huella, agente, ahora) →
  usuario` o `FirmaInvalida(motivo)` con los motivos de E13; usadas en memoria con purga, tope de
  61 minutos y 30 s de tolerancia (P-03, D-03); se marca usada solo si verifica completa.
  `__init__.py` con lo público. Depende de T2 y T4.
- [x] **T6** `tests/firma_util.py` (autenticador falso: claves generadas, arma `authenticatorData`,
  `clientDataJSON` y firma, con banderas y campos alterables) y `test_spec0014_firma.py`: los tres
  algoritmos, cada motivo de rechazo, configuración inválida (cada forma), reuso, vencimiento y
  tolerancia, tope de tamaño, `422` sin reflejar el valor, que nada de la firma va al log (RF-05).
  Depende de T5.
- [x] **T7** `test_spec0004_sistema.py`: `firma` no importa ningún módulo, y las dependencias
  nuevas `broker/aprobacion/identidad/secretos → firma` quedan permitidas (P-01). Depende de T5.

## El broker exige la firma (H1)
- [x] **T8** `secretos/canal.py`: `PedidoAccion.aprobacion: FirmaAprobacion | None` e
  `InformeBroker.aprobacion: EstadoVerificacion | None` (opcional: un broker anterior no lo trae).
  Depende de T4.
- [x] **T9** `broker/servicio.py`: `ConfigBroker.aprobadores_config`, carga al arrancar (sin
  archivo: aviso en el log y `verificada: false`; inválido: `error` y toda `siempre` niega, E4),
  paso de la firma en el orden de P-08, `403` con `codigo: "aprobacion"` y `motivo`, auditoría con
  el aprobador o el motivo (E13), bloque `aprobacion` en `/estado` (sin claves). Depende de T5 y
  T8.
- [x] **T10** `test_spec0014_broker.py`, contra el broker en `ASGITransport`: sin archivo nada
  cambia; con archivo, `siempre` sin firma, con firma de otra acción, de otros parámetros, de otro
  agente, vencida, usada y de una credencial desconocida → `403`; `si_contaminada` y `nunca` sin
  firma siguen; una `siempre` sin firma no revela si falta su secreto; latencia de la verificación
  < 5 ms (p50). Depende de T9 y T6.

## El principal pide y entrega la firma (H2, H3)
- [x] **T11** `db/postgres/003_firma_aprobacion.sql`: `requiere_firma` y `firma` en
  `aprobaciones`, tabla `passkeys` con sus `CHECK` y tope por usuario (plan, modelo de
  datos).
- [x] **T12** `aprobacion/modelos.py`, `almacen.py` y `puerta.py`: `Solicitud.requiere_firma`;
  `crear` la guarda; `decidir` recibe la firma (exigida si `requiere_firma` y se aprueba, P-03,
  P-04) y la guarda; `consumir` y `consumir_por_huella` la devuelven y la borran; vencer la borra;
  `exigir` devuelve la firma. `desafio(id, persona)` calcula `vence` y el desafío. El almacén en
  memoria de las pruebas igual que el de Postgres. Depende de T2, T5 y T11.
- [x] **T13** `aprobacion/rutas.py`: `POST /solicitudes/{id}/desafio` y `firma` en la decisión,
  con los códigos del contrato; `para_aprobador` suma `requiere_firma`. Depende de T12.
- [x] **T14** `secretos/ejecutor.py`, `remoto.py` y `broker.py`: el protocolo `Ejecutor` recibe la
  firma (el local la ignora, E11); el remoto la manda y traduce `codigo: "aprobacion"` a `403` sin
  motivo para el agente y con motivo en el log; informe del broker cacheado (en `preparar`, en
  `/secretos/estado` y al recibir `aprobacion`), `requiere_firma` según P-05; la firma de la puerta
  llega al ejecutor; bloque `aprobacion` en `/secretos/estado` (E12). REST y MCP (por huella) igual.
  Depende de T8, T12.
- [x] **T15** `test_spec0014_flujo.py`, en los dos modos (`modo_broker`): `202` → desafío → firma
  del autenticador falso → decisión → reintento REST y MCP → `200` con la firma en el broker;
  principal «comprometido» (solicitud aprobada y boleto válido en la base, sin firma) → `403`;
  firma inválida al decidir → `422` y sigue pendiente; aprobar sin firma → `422`; negar sin firma;
  sin `APROBADORES_CONFIG`, `requiere_firma` falso y las pruebas de SPEC-0006/0007/0010 sin
  cambios; informe sin llegar → `requiere_firma` verdadero. Depende de T13, T14 y T10.

## Passkeys del aprobador (H2)
- [x] **T16** `identidad/passkeys.py` y `identidad/rutas.py`: desafío de registro en memoria (5
  min, por usuario), alta con `verificar_registro`, lista con el bloque para copiar, baja; solo
  aprobadores, CSRF, tope de 5 (E5, P-06). `almacen.py` con las consultas. Depende de T3 y T11.
- [x] **T17** `test_spec0014_passkeys.py`: alta válida por algoritmo, desafío ajeno o vencido,
  origen distinto, clave ilegible, algoritmo que no calza, lector → `403`, tope, baja, el bloque
  pega tal cual en un `ConfiguracionAprobadores` válido. Depende de T16.
- [x] **T18** Integración (`-m integracion`): migración 003, consultas nuevas del almacén
  (firma guardada, devuelta y borrada al usar y al vencer) y de passkeys. Depende de T12 y T16.

## Frontend (H2, H4)
- [x] **T19** `src/webauthn.ts` + `webauthn.test.ts`: base64url ida y vuelta, opciones de
  `create` y `get` desde las respuestas de la API, firma para enviar desde la aserción, bloque para
  copiar, mensajes por motivo (E8). `api/cliente.ts`: rutas nuevas.
- [x] **T20** `paginas/Aprobacion.tsx`: aprobar una `requiere_firma` pide la passkey (sin WebAuthn
  o sin contexto seguro, lo dice); sección «Tu passkey de aprobación» para aprobadores (registrar,
  copiar el bloque, quitar). `paginas/Secretos.tsx`: estado de la verificación en el broker (E12).
  Depende de T19, T13, T14 y T16.

## Despliegue y documentos
- [x] **T21** `config/aprobadores.ejemplo.json`, `despliegue/red-aislada/aprobadores.yml` (monta
  el archivo y `APROBADORES_CONFIG` solo en el broker), `verificar.sh` (lo detecta: `app` sin el
  archivo; el principal comprometido pide `github.borrar_repo` directo al broker sin firma → `403`
  `aprobacion`; `/estado` del broker con `verificada`), `ci.yml` suma `-f aprobadores.yml` (P-10),
  `.env.example`. Depende de T9.
- [x] **T22** `context.md` (módulo `firma`, dependencias, aprobación verificada), README (cómo
  activarla), hoja de ruta y `PROGRESS.md`. Depende de todo lo anterior.

## Validación
- [x] **T23** Las 5 capas en local: ruff, mypy (`--platform linux`), pip-audit, bandit, pytest
  completo, integración, `npm test` y build, Trivy de la imagen nueva, `verificar.sh` con y sin
  `aprobadores.yml`, gitleaks en el hook.
- [x] **T24** **Con Alex:** guía de validación 5 del plan (Windows Hello en `localhost`,
  `github.borrar_repo` aprobada con la passkey, reuso → `usada`, log del broker con el aprobador,
  latencia).
  Hecha el 2026-12-10, con la firma ya en la página del broker (SPEC-0015): el reintento por `app`
  dio `403`, y pedirle la acción directo al broker con su token y la solicitud gastada dio `403`
  `usada`. Latencia, medida en la imagen (300 firmas ES256 de prueba): verificar p50 0,13 ms y
  consumir p50 0,004 ms (criterio < 5 ms).

## Análisis
- **Ruta crítica:** T1 → T3 → T4 → T5 → T9 → T14 → T15 → T20 → T23 → T24.
- **En paralelo:** T6–T7 con T8; T11 apenas empieza (no depende de `firma`); T16–T17 con T12–T15;
  T19 con todo el backend; T21 apenas esté T9.
- **Mismo archivo, en secuencia:** `secretos/canal.py` (T8) antes de `remoto.py` (T14);
  `aprobacion/puerta.py` (T12) antes de `secretos/broker.py` (T14); `identidad/rutas.py` solo T16;
  `Aprobacion.tsx` solo T20.
- **Tareas grandes:** T12 y T14 tocan varios archivos, pero cada una es un solo cambio coherente
  (la firma atraviesa la puerta; la firma atraviesa el canal). Partirlas dejaría el árbol sin
  compilar entre medio.
- **Omisiones revisadas:**
  - el aviso por webhook (SPEC-0006 E13) no cambia: la acción de `notificar` es `nunca`;
  - el egreso web no pasa por el broker y no tiene credenciales: queda fuera, como dice la spec;
  - la segunda opinión no interviene.
- **Bloqueo posible:** WebAuthn exige contexto seguro. La validación manual va por
  `http://localhost:<APP_PUERTO>`, no por `127.0.0.1`: el `rp_id` tiene que ser un dominio, y el
  ejemplo usa `localhost`.
