# SPEC-0014 — Plan

> Estado: **aprobado** (Alex, 2026-12-07) · Spec: [spec.md](spec.md) · Tareas: [tasks.md](tasks.md)

## Contexto técnico
- **El proceso principal decide la aprobación.** `SecretBroker.ejecutar` (`app/secretos/broker.py`)
  calcula el motivo (`siempre` o sesión contaminada), revisa la salida y llama a
  `Puerta.exigir` (`app/aprobacion/puerta.py`). Este crea la solicitud (`202`) o consume el boleto
  en Postgres. Recién después llama a `ejecutor.ejecutar(accion, valores, agente)`.
- **La huella ya ata la acción exacta.** `huella({"accion", "metodo", "valores"})`
  (`app/aprobacion/huella.py`) es el SHA-256 del JSON canónico de los valores **ya validados**. El
  broker aparte vuelve a validar los parámetros con su propia configuración, así que puede
  recalcular la misma huella sin que se la manden.
- **El canal al broker** (`app/secretos/canal.py`) es estricto: `PedidoAccion` lleva solo `agente`
  y `parametros`; los errores vuelven con `codigo` y el principal los traduce (`remoto._error`).
  `InformeBroker` (`GET /estado` del broker) ya trae nombres y el estado de la fuente.
- **Lo que guarda la solicitud no sirve para firmar.** `Solicitud.parametros` es la versión
  saneada y truncada para mostrar. La firma tiene que ir sobre la huella (`Solicitud.huella`), no
  sobre lo que se muestra.
- **Identidad (SPEC-0009):** cuentas en `personas`, sesión por cookie, `Depends(aprobador)` exige
  CSRF en las escrituras. No hay passkeys.
- **No hay biblioteca criptográfica.** `requirements.txt` trae FastAPI, Pydantic, httpx y asyncpg.
- **La red aislada** (`despliegue/red-aislada/`) usa archivos de compose que se suman
  (`gestor.yml`, `referencia.yml`, `opinion.yml`) y `verificar.sh` los detecta. La configuración de
  acciones de ejemplo ya trae una acción `siempre`: `github.borrar_repo`.

## Estructura
```
backend/app/firma/                 # NUEVO. Sin dependencias de otros módulos (como app/opinion)
  __init__.py                      # lo público
  canonico.py                      # huella() (movida desde aprobacion/huella.py) y desafio()
  webauthn.py                      # verificar una aserción y un registro; ES256, EdDSA, RS256
  aprobadores.py                   # ConfiguracionAprobadores (APROBADORES_CONFIG) + cargar
  verificador.py                   # Verificador: firma → usuario, o FirmaInvalida(motivo); usadas
  modelos.py                       # FirmaAprobacion (lo que viaja), EstadoVerificacion
backend/app/broker/servicio.py     # carga APROBADORES_CONFIG; exige la firma en las `siempre`
backend/app/secretos/canal.py      # PedidoAccion.aprobacion; InformeBroker.aprobacion
backend/app/secretos/remoto.py     # manda la firma; traduce `codigo: "aprobacion"` a 403
backend/app/secretos/ejecutor.py   # el protocolo Ejecutor recibe la firma (el local la ignora)
backend/app/secretos/broker.py     # pasa la firma de la puerta al ejecutor; requiere_firma
backend/app/aprobacion/            # requiere_firma y firma en la solicitud; ruta del desafío
  huella.py                        # usa app.firma.huella (misma función, mismo resultado)
  puerta.py                        # exigir devuelve la firma; decidir la exige si corresponde
  almacen.py, modelos.py, rutas.py
backend/app/identidad/             # registro de passkeys del aprobador
  passkeys.py                      # NUEVO: desafío de registro en memoria, alta, lista, baja
  rutas.py
backend/db/postgres/003_firma_aprobacion.sql   # NUEVO
frontend/src/webauthn.ts (+ .test.ts)          # NUEVO: base64url, opciones, bloque para copiar
frontend/src/paginas/Aprobacion.tsx            # pide la passkey al aprobar; sección «Tu passkey»
frontend/src/paginas/Secretos.tsx              # estado de la verificación en el broker
config/aprobadores.ejemplo.json                # NUEVO
despliegue/red-aislada/aprobadores.yml         # NUEVO: monta el archivo solo en el broker
despliegue/red-aislada/verificar.sh            # casos de la verificación
.github/workflows/ci.yml                       # la red aislada del CI suma aprobadores.yml
```

## Decisiones del plan
- **P-01 — Módulo nuevo `app/firma`, sin dependencias.** Lo usan el broker (verificar), la
  aprobación (calcular el desafío y adelantar la verificación) e identidad (registro). Si viviera
  en `aprobacion`, el broker tendría que importar `aprobacion`, que trae Postgres e `inyeccion`.
  Dependencias nuevas: `broker → firma`, `aprobacion → firma`, `identidad → firma`,
  `secretos → firma` (solo los modelos del canal). `firma` no importa ningún módulo. Lo verifica una
  prueba de arquitectura, como `test_spec0013` con `opinion`.
- **P-02 — El desafío firma la huella, no los parámetros.**
  `desafio = SHA-256(JSON canónico de {"huella": hex, "agente", "solicitud", "vence": ISO UTC})`.
  La huella ya cubre la acción, el método y los valores validados. El broker la recalcula con
  **sus** valores validados y **su** método: si el principal cambia un parámetro o la acción, el
  desafío no coincide. `huella()` se mueve a `app/firma/canonico.py` sin cambios; `aprobacion`
  la reexporta, y una prueba fija un vector para que no cambie nunca.
- **P-03 — El vencimiento de la firma es el del boleto.** La ruta del desafío fija
  `vence = ahora + minutos_boleto` y lo devuelve; la decisión lo trae de vuelta con la firma. El
  principal acepta `vence` entre ahora y `ahora + minutos_boleto + 30 s`. El broker rechaza lo
  vencido (con 30 s de tolerancia) y todo `vence` a más de 61 minutos (el máximo de
  `minutos_boleto` más la tolerancia).
- **P-04 — El principal también verifica, pero solo cuenta el broker.** Al decidir, el principal
  verifica la firma con la passkey guardada en su base y con el `rp_id` y los orígenes que le
  informa el broker. Sirve para avisar en el momento (E8: «tu passkey no está en el broker», firma
  cancelada) en vez de fallar recién al ejecutar. No es un control: un principal comprometido se lo
  salta, y el broker vuelve a verificar con lo suyo.
- **P-05 — La app sabe si la firma hace falta por el informe del broker.** `InformeBroker` suma
  `aprobacion: {verificada, error, rp_id, origenes, credenciales (ids), acciones_siempre}`. Nunca
  claves públicas: solo ids, que no son secretos. El principal lo lee al arrancar
  (`preparar`) y en cada `/secretos/estado`, y lo vuelve a leer si el broker responde
  `codigo: "aprobacion"`. Una solicitud nace con `requiere_firma = true` si la acción está en
  `acciones_siempre` del broker con la verificación activa. Si el informe no llegó (broker caído),
  la solicitud nace con `requiere_firma = true` para toda `siempre` en modo aparte: es el lado
  seguro (a lo sumo pide una firma de más).
- **P-06 — Registro sin attestation.** El navegador entrega la clave pública en SPKI con
  `response.getPublicKey()` y el algoritmo con `getPublicKeyAlgorithm()`, así que no hace falta
  parsear CBOR. El principal comprueba el `clientDataJSON` (tipo `webauthn.create`, desafío y
  origen) y que la clave se pueda leer, y la guarda. La confianza la da el operador al copiarla en
  `APROBADORES_CONFIG`, no el registro. El desafío de registro vive en memoria 5 minutos, por
  usuario (un solo worker).
- **P-07 — `APROBADORES_CONFIG` en JSON**, como el resto de `config/`:
  ```json
  {
    "rp_id": "localhost",
    "origenes": ["http://localhost:8000"],
    "aprobadores": [
      {"usuario": "alex", "credenciales": [
        {"id": "<base64url>", "algoritmo": -7, "clave_publica": "<SPKI en base64>"}
      ]}
    ]
  }
  ```
  Al cargar se valida todo: forma, ids únicos, que la clave se lea y que el algoritmo calce con el
  tipo de clave. Inválido → `error` en el informe y toda `siempre` da `403` (E4).
- **P-08 — Orden en el broker:** token → forma → límite → acción → parámetros → **firma** (solo
  `siempre`) → ejecutar. La firma va después de validar los parámetros porque los necesita para la
  huella, y antes de mirar el secreto: una acción sin firma no revela si su secreto está cargado.
  La firma se marca usada recién cuando verifica completa.
- **P-09 — `cryptography` como dependencia de ejecución**, fijada a la última versión al momento de
  implementar. La imagen ya trae OpenSSL de Debian; `cryptography` trae su propia copia en la
  rueda, que también escanean `pip-audit` y Trivy.
- **P-10 — El CI levanta la red aislada con `aprobadores.yml`.** El compose base sigue sin la
  verificación (P-2 de la spec), pero el CI prueba el caso que importa. `verificar.sh`, con el
  archivo montado, simula el principal comprometido: entra al contenedor `app`, lee el token de
  servicio del archivo de secretos y le pide `github.borrar_repo` directo al broker sin firma.
  Espera `403` con `codigo: "aprobacion"`. También comprueba que `app` no tiene el archivo.

## Modelo de datos
`003_firma_aprobacion.sql`:
- `solicitudes_aprobacion`: `requiere_firma boolean NOT NULL DEFAULT false` y `firma jsonb NULL`.
  La firma se guarda solo al aprobar y se borra (`NULL`) al usar o vencer la solicitud.
- `passkeys`: `id text PRIMARY KEY` (base64url, ≤ 1366 caracteres), `usuario text REFERENCES
  personas ON DELETE CASCADE`, `nombre text` (1–40), `algoritmo int CHECK (IN (-7, -8, -257))`,
  `clave_publica bytea` (≤ 1 KB), `creada timestamptz`. Tope de 5 por usuario.

## Contratos
**Broker** (`POST /interno/v1/acciones/{id}`), cuerpo:
```json
{"agente": "demo", "parametros": {...},
 "aprobacion": {"solicitud": "...", "vence": "2026-12-07T15:00:00Z", "credencial": "<b64url>",
                "autenticador": "<b64url>", "cliente": "<b64url>", "firma": "<b64url>"}}
```
`aprobacion` es opcional. Rechazo: `403 {"detail": "Aprobación no verificada por el broker",
"codigo": "aprobacion", "motivo": "sin-firma" | "credencial" | "firma" | "desafio" | "vencida" |
"usada" | "config"}`. El `motivo` va al principal para el log; al agente le llega el `403` de
siempre, sin motivo.

**Principal:**
- `POST /api/v1/aprobacion/solicitudes/{id}/desafio` (aprobador, CSRF) →
  `{"desafio", "vence", "rp_id", "credenciales": [ids de esta persona que el broker conoce]}`. `409`
  si no está pendiente o no pide firma.
- `POST /api/v1/aprobacion/solicitudes/{id}/decision` suma `firma` (la forma de arriba, sin
  `solicitud`). Aprobar una que pide firma sin ella da `422` (`falta_firma`). Con una firma que no
  verifica, `422` con el motivo, y la solicitud sigue pendiente.
- `GET/POST /api/v1/identidad/passkeys`, `POST /api/v1/identidad/passkeys/desafio`,
  `DELETE /api/v1/identidad/passkeys/{id}` (aprobador). La lista trae, por cada passkey, el bloque
  JSON listo para pegar en `APROBADORES_CONFIG`.
- `GET /api/v1/secretos/estado` suma el bloque `aprobacion` del broker (E12).

## Riesgos
| Categoría | Riesgo | Mitigación |
|---|---|---|
| Seguridad | Errores al verificar WebAuthn a mano (banderas, rpIdHash, comparación del desafío) | Vectores con claves generadas en las pruebas, un caso por motivo de rechazo y por algoritmo, y la passkey real en la validación manual |
| Seguridad | `cryptography` suma superficie | Mantenida, con pip-audit y Trivy; solo se usa para verificar |
| Técnico | El principal y el broker calculan la huella distinto (tipos de los valores) | Misma función y un vector fijo; una prueba de punta a punta en los dos modos con `ASGITransport` |
| Técnico | Informe del broker viejo en el principal | Releer al recibir `codigo: "aprobacion"`; si no hay informe, pedir firma (P-05) |
| Rendimiento | Verificar suma latencia | Una verificación ECDSA/RSA cuesta décimas de ms; se mide (criterio < 5 ms) |
| Mantenibilidad | El frontend de WebAuthn no se puede probar con `node --test` | La lógica pura (base64url, opciones, bloque) en `webauthn.ts` con pruebas; el componente solo llama a `navigator.credentials` |

## Guía de validación
1. **Unitarias:** `app/firma` (vectores, cada motivo, cada algoritmo, configuración inválida, reuso,
   vencimiento y tolerancia); broker aparte con la verificación activa (sin firma, con firma de
   otra acción o de otros parámetros, simulando el principal comprometido con boleto válido y sin
   firma); flujo completo en los dos modos; sin `APROBADORES_CONFIG`, SPEC-0006/0007/0010 sin
   cambios; arquitectura (`firma` no importa módulos).
2. **Integración:** la migración 003 y las consultas nuevas del almacén y de passkeys.
3. **Frontend:** `webauthn.test.ts` y build.
4. **Red aislada:** `verificar.sh` con `aprobadores.yml` (P-10).
5. **Manual con Alex:** registrar una passkey de Windows Hello en `localhost`, copiarla en
   `config/aprobadores.json`, reiniciar el broker, pedir `github.borrar_repo` desde un agente y
   aprobar con la passkey. Comprobar: la acción llega al broker con la firma, el log del broker
   registra al aprobador, un reintento con la misma firma da `403` (`usada`) y la verificación
   suma menos de 5 ms.
6. **Las 5 capas** en verde.

## Excepciones a las reglas del proyecto
- **Una dependencia nueva de ejecución** (`cryptography`, P-09): no hay forma razonable de
  verificar ECDSA y RSA sin ella.
- Ninguna otra: el broker sigue sin base y sin rutas para personas, la red sigue saliendo solo de
  `salida.py` e `interno.py`, y `app/firma` no hace red.
