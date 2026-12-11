# SPEC-0016 — Tareas

> Spec: [spec.md](spec.md) · Plan: [plan.md](plan.md). Se marcan al terminarlas. Cada tarea cierra
> con sus pruebas en verde. Las rutas son desde la raíz del repo; `app/` y `tests/` están en
> `backend/`.

## Certificados y contextos TLS (`app/pki`, sin dependencias de otros módulos)
- [x] **T1** `app/pki/emitir.py`: CA EC P-256 (5 años, `pathlen:0`) y certificados de servidor y de
  cliente (90 días), con las extensiones que pide `VERIFY_X509_STRICT` (SKI, AKI, `KeyUsage`) y su
  uso extendido. Valida nombres DNS e IP sin reflejar el valor. Reutiliza la CA que haya. Archivo
  nuevo `0600`; existente, sobrescrito en el mismo archivo sin cambiar permisos (P-08).
  `tests/test_spec0016_emitir.py`. (E4, RF-05)
- [x] **T2** `app/pki/__main__.py`: `emitir --salida --nombre --dias --solo`, árbol `ca/`,
  `broker/`, `app/`. No imprime claves ni contenido. Pruebas en el mismo archivo. Depende de T1.
- [x] **T3** `app/pki/contexto.py`: contexto rotativo (delega `wrap_bio`, revisa los archivos como
  mucho cada 30 s con reloj inyectable, solo asigna uno completo y vigente), `sslobject_class` que
  exige el uso extendido, TLS 1.2 mínimo, `VERIFY_X509_STRICT`, solo la CA dada. Tres formas:
  cliente de `app`, servidor del canal y servidor de la página. Errores que nombran la variable,
  nunca la ruta (P-02, P-03). Depende de T1.
- [x] **T4** `app/pki/estado.py` (vencimientos de cert y CA, aviso a 14 días, vencido, último error
  de recarga) y `app/pki/__init__.py` con lo público. Depende de T3.
- [x] **T5** `tests/tls_util.py` (certificados de prueba y un servidor TLS en `127.0.0.1`) y
  `tests/test_spec0016_contexto.py`: sin certificado, de otra CA, vencido, sin uso extendido, con
  el uso cambiado y nombre que no calza, **sin que se lea la petición**; rotación válida, a medio
  escribir, con clave que no calza y vencida; cambio de CA en vivo. (E1, E2, E7, CE-2) Depende de
  T4.
- [x] **T6** Arquitectura: `test_spec0014_firma.py` permite `cryptography` en `{firma, pki}`
  (cambio intencional, con comentario) y `test_spec0004_sistema.py` suma `secretos → pki`,
  `broker → pki` y que `pki` no importa módulos (P-01). Depende de T4.

## El canal desde `app` (H1, H4)
- [x] **T7** `app/egresos/interno.py`: `ClienteInterno` acepta un `SSLContext`; `CanalCaido`
  distingue certificado de conexión, sin más datos; función de la regla de URL del broker, aparte
  de `validar_url` para no cambiar Vault ni el modelo (P-07).
  `tests/test_spec0016_url.py` con `fd00::1`, `2130706433`, FQDN, loopback y etiqueta. (E9, RF-08)
- [x] **T8** Pruebas existentes que usan `http://broker.prueba:8001` (`tests/broker_util.py`,
  `test_spec0015_broker.py`) pasan a un nombre sin puntos (cambio intencional). Depende de T7.
- [x] **T9** `app/core/config.py` (`secretos_broker_ca`, `_cert`, `_clave`), `app/secretos/remoto.py`
  (`crear_ejecutor_remoto`: configuración completa o nada, `http` con variables TLS es inválido) y
  `app/main.py` (se las pasa). `tests/test_spec0016_principal.py`: cada caso a medias da `503` con
  el motivo en `/estado`, sin rutas; nunca cae a `http`. (P-06, RF-02) Depende de T4, T7, T8.

## El broker (H1, H3)
- [x] **T10** `app/broker/servicio.py`: `ConfigBroker` con `broker_tls_*`, `firma_tls_*` y
  `salud_puerto`; armado de contextos (a medias → no arranca, nombra la variable); puertos
  distintos; app de salud que solo responde `/api/v1/health`. `app/broker/despacho.py`: tercer
  puerto. (P-05, P-06, RF-01, RF-03) Depende de T4.
- [x] **T11** `app/arranque.py`: escuchas `(host, puerto, contexto)`, un `uvicorn.Server` por cada
  una con la misma instancia; solo el primero corre el ciclo de vida y captura señales, y detiene a
  los demás (P-04). `app/broker/__main__.py` arma las escuchas. El principal conserva su camino;
  `test_spec0015_broker.py` se ajusta si cambia la firma de `servir` (cambio intencional). Depende
  de T10.
- [x] **T12** `Dockerfile`: el `HEALTHCHECK` usa `SALUD_PUERTO` (8003) cuando hay
  `BROKER_TLS_CERT`. Depende de T10.
- [x] **T13** `tests/test_spec0016_broker.py`, con el broker **servido de verdad** en `127.0.0.1`:
  token ausente con certificado válido da `401`; una acción, un anuncio y una firma por TLS; rotar
  y comprobar que siguen; la página con y sin TLS; la salud solo en loopback; apagado limpio con
  `SIGTERM` en Linux. (RF-03, RF-06, CE-3) Depende de T5, T9, T11.

## Estado en el dashboard (H3 E8, H4 E10)
- [x] **T14** `app/secretos/canal.py` (`InformeBroker.canal`, opcional), `app/broker/servicio.py`
  (lo informa), `app/secretos/remoto.py` y `app/secretos/broker.py` (suma lo de `app`; avisos de
  canal en claro, vence pronto, vencido y página `https` mal configurada).
  `tests/test_spec0016_estado.py`: sin rutas, claves ni números de serie. (E8, E10, RF-07) Depende
  de T9, T10.
- [x] **T15** `frontend/src/secretos.ts` y `secretos.test.ts`: lógica de la ficha del canal (modo,
  vencimientos, tono según la regla de color); `paginas/Secretos.tsx` la muestra. Depende de T14
  (solo del contrato del plan).

## Despliegues (H2 E6)
- [x] **T16** `despliegue/red-aislada/preparar.sh`: emite en `secretos/tls/` con la imagen (la
  construye si falta); claves `644` dentro de directorio `700`; no reemplaza lo que ya existe.
  Depende de T2.
- [x] **T17** `despliegue/red-aislada/compose.yml`: certificados como *secrets*, URL `https`,
  variables de los dos servicios, `ca.key` en ninguno. Comprobar con `docker compose config` que
  `aprobadores.yml`, `gestor.yml`, `opinion.yml` y `referencia.yml` no los pierden. (P-09, RF-09)
  Depende de T12, T16.
- [x] **T18** `despliegue/red-aislada/verificar.sh`: pasos nuevos (guía de validación 4 del plan) y
  la sección 12 llama al broker por TLS. Ajustar `.github/workflows/ci.yml` si hace falta. Depende
  de T17.
- [x] **T19** `docker-compose.override.ejemplo.yml`, `.env.example` y `.env.broker.example`: las
  variables y el comando para emitir. `docker-compose.yml` solo gana un comentario: sigue en claro.
  Depende de T10.

## Documentación
- [x] **T20** README (emitir, rotar, CA externa, montar directorio si se rota por renombrado,
  guardar `ca.key` fuera, revocar = rotar), `.claude/context.md` (broker, `app/pki`, dependencias),
  hoja de ruta y `.claude/PROGRESS.md`. Depende de T18, T19.

## Validación
- [x] **T21** Las 5 capas en local: ruff, mypy (`--platform linux`), pip-audit, bandit, pytest
  completo, integración, `npm test` y los dos builds, Trivy, `verificar.sh` con y sin
  `aprobadores.yml`, gitleaks.
- [x] **T22** Latencia p50 de una acción en la red aislada con y sin TLS: menos de 5 ms de
  diferencia. (CE-4) Depende de T18.
- [x] **T23** **Con Alex:** levantar con el override de ejemplo, ver la ficha del canal en
  `/modulos/secretos`, rotar el certificado del broker con una solicitud pendiente y firmarla
  después sin reiniciar. Hecha el 2026-12-11 con las líneas de TLS del ejemplo en el override local:
  el broker pasó a servir el certificado nuevo sin reiniciar ningún contenedor, la solicitud
  pendiente se firmó y aprobó después, y la acción salió con su boleto.

## Análisis
- **Ruta crítica:** T1 → T3 → T4 → T10 → T11 → T13 → T17 → T18 → T21.
- **En paralelo:** T2 con T3; T7–T8 desde el principio; T6 con T5; T15 apenas esté fijo el
  contrato; T19 con T16.
- **Mismo archivo, en secuencia:** `broker/servicio.py` T10 antes de T14; `secretos/remoto.py` T9
  antes de T14; `test_spec0015_broker.py` T8 antes de T11.
- **Lo más incierto: T11**, porque toca el arranque endurecido que comparten los dos procesos. Si
  el apagado con varios servidores da problemas, se resuelve ahí antes de seguir con T13.
- **Bloqueos:** `backend/.venv` no existe en el equipo, así que las pruebas corren en un contenedor
  con Python 3.13; las de apagado por señal solo tienen sentido en Linux.
- **Fuera de estas tareas:** CRL u OCSP y la renovación automática (fuera de alcance en la spec).
- **Entrega:** un solo PR. Entre T9 y T17 la red aislada queda a medias, así que no conviene
  partirlo antes.
