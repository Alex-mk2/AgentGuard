# SPEC-0019 — Plan: publicar la imagen en GHCR

> Estado: **aprobado** (Alex, 2026-12-13) · [spec](spec.md)

## Cómo queda

```
push a main ──► comprobar (solo lectura) ──artefacto──► publicar (escritura)
                 construir                                cargar la imagen
                 Trivy                                    subir sha-<commit>
                 arrancar sin base                        atestar el digest
                 guardar la imagen                        mover main

PR que toca la publicación ──► comprobar          (publicar se omite)
```

## Archivos

| Archivo | Cambio |
|---|---|
| `.github/workflows/publicar.yml` | Nuevo: los dos trabajos |
| `despliegue/trivy.sh` | Nuevo: el criterio de Trivy, en un solo lugar |
| `.github/workflows/ci.yml` | La capa `imagen` llama a `trivy.sh` |
| `despliegue/publicar/publicar.sh` | Nuevo: `subir` y `mover-main` |
| `docker-compose.imagen.yml` | Nuevo: usar la imagen publicada |
| `backend/tests/test_spec0019_publicar.py` | Nuevo |
| `backend/requirements-dev.txt` | `PyYAML` y `types-PyYAML`, para leer los workflows en las pruebas |
| `README.md`, `.claude/context.md`, `docs/specs/hoja-de-ruta.md` | Documentación |

## Decisiones

- **P-01 — Dos trabajos.** La construcción ejecuta código de terceros (`npm ci`, `pip install`), así
  que corre con `contents: read`. El permiso de escritura lo tiene solo `publicar`, que no construye
  nada. Se descartó un único trabajo: una dependencia maliciosa correría junto al permiso de
  publicar.
- **P-02 — La imagen pasa como artefacto** (`docker save`, un día de retención). Así se publica la
  misma que se comprobó (E2). Se descartó reconstruirla en `publicar`: podría salir distinta.
- **P-03 — `comprobar` corre también en los PR que tocan la publicación** (`publicar.yml`,
  `despliegue/publicar/**`, `despliegue/trivy.sh`). Permite probar la mitad del flujo antes de
  integrar. No es un check obligatorio: la protección de `main` no cambia.
- **P-04 — Sin acciones de terceros.** `actions/checkout`, `upload-artifact` v7.0.2,
  `download-artifact` v8.0.2 y `attest` v4.2.2, fijadas por SHA; el resto es `docker` y `gh`.
- **P-05 — La lógica va en un guion**, no en el YAML, para probarla con dobles de `docker`, `curl` y
  `gh`.
- **P-06 — `sha-<commit>` no se sobrescribe** (RF-04). Antes de subir se consulta el registro:
  `200` usa el digest que ya está, `404` sube, cualquier otra respuesta falla.
- **P-07 — `main` se mueve solo si el commit sigue siendo la punta de la rama**, y después de
  atestar (RF-04, RF-05). Se re-etiqueta por digest (`imagetools create --prefer-index=false`: sin esa opción
  queda envuelta en un índice con otro digest) y se comprueba que quedó el mismo. Las corridas
  de `publicar` van en fila, sin cancelarse.
- **P-08 — Archivo de compose aparte** (`docker-compose.imagen.yml`, con `pull_policy: always`), y
  se levanta con `--no-build`. `docker-compose.yml` no cambia (E8). Al pasar `-f`, compose no suma
  solo el `docker-compose.override.yml`: el README lo dice.

## Permisos y disparadores

| | Disparo | Permisos |
|---|---|---|
| `comprobar` | push a `main` y PR filtrado | `contents: read` |
| `publicar` | solo push a `main` | `contents: read`, `packages: write`, `id-token: write`, `attestations: write` |

`id-token` es lo que permite firmar la atestación sin guardar ninguna clave.

## Reglas del proyecto
- **Excepción a «el CI corre solo en PR».** Publicar no es una verificación, sino la entrega de lo ya
  integrado. El repo es público, así que no gasta cuota. Se anota en `context.md` §7.
- Sin secretos nuevos; acciones fijadas por SHA, que Dependabot ya actualiza.

## Pruebas
- **Del workflow:** solo `publicar` escribe; solo corre con push a `main`; no construye; toda acción
  del repo va fijada por SHA; `ci.yml` y `publicar.yml` usan el mismo `trivy.sh`.
- **Del guion:** no vuelve a subir un `sha-` existente; una respuesta inesperada del registro falla;
  una corrida atrasada no mueve `main`; un digest distinto falla.
- **En el PR:** `comprobar` corre de verdad.

## Lo que solo se puede probar después de integrar
Subir, atestar y mover `main` necesitan un push a `main`. Si algo falla ahí, se arregla en un
`fix/`. No está comprobado cómo responde GHCR cuando el paquete todavía no existe (P-06): si no es
`404`, la primera corrida fallará sin publicar nada.

## Validación manual (Alex)
1. Ver la corrida de «Publicar» en la pestaña Actions.
2. Hacer público el paquete (una vez, sin vuelta atrás).
3. `docker logout ghcr.io` y `docker pull ghcr.io/alex-mk2/agentguard:main`.
4. `gh attestation verify oci://ghcr.io/alex-mk2/agentguard:main -R Alex-mk2/AgentGuard` acepta; con
   una imagen construida en local, no encuentra atestación.
5. Levantar el stack con `docker-compose.imagen.yml` y abrir el dashboard.

## Riesgos
- Una imagen publicada queda pública aunque después se le encuentre una vulnerabilidad. Se corrige
  con la siguiente; no se reconstruye sola.
- Quien controle `main` controla lo que se publica: la atestación prueba el origen, no que el código
  sea bueno.
