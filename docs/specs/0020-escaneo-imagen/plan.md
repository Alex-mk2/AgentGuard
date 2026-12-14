# SPEC-0020 — Plan: escaneo programado de la imagen publicada

> Estado: **borrador, por aprobar** · [spec](spec.md)

## Flujo

```
cada día / a mano ──► escanear (solo lectura) ──informe──► avisar (issues: write)
                      descargar la imagen                  limpia:     cierra el issue
                      trivy.sh                             vulnerable: abre o actualiza; falla

error al escanear ──► escanear en rojo, avisar no corre
PR que toca el escaneo ──► escanear            (avisar se omite)
```

## Archivos

| Archivo | Cambio |
|---|---|
| `.github/workflows/escanear.yml` | Nuevo: los dos trabajos |
| `despliegue/escaneo/escanear.sh` | Nuevo: descarga, escanea y entrega resultado, digest, commit e informe |
| `despliegue/escaneo/avisar.sh` | Nuevo: abre, actualiza o cierra el issue |
| `despliegue/trivy.sh` | Sale con 3 si hay hallazgos; opcionalmente los copia a un archivo |
| `backend/tests/test_spec0020_escaneo.py` | Nuevo |
| `README.md`, `.claude/context.md`, `docs/specs/hoja-de-ruta.md` | Documentación |

## Decisiones

- **P-01 — Dos trabajos.** `escanear` monta el socket de Docker en el contenedor de Trivy, así que
  solo lee. `avisar` puede escribir issues y no usa Docker (RF-01).
- **P-02 — Código de salida 3 para los hallazgos.** Trivy sale con 1 cuando falla, igual que su valor
  por defecto al encontrar algo. Con `--exit-code 3` se distinguen: 0 limpia, 3 vulnerable, otro
  valor «no se pudo escanear» (E8). Comprobado con `aquasec/trivy:0.76.2`: imagen vieja 3, imagen
  inexistente 1, sin red 1. El CI y la publicación siguen fallando igual (RF-03).
- **P-03 — El informe son solo las vulnerabilidades con arreglo.** `trivy.sh` copia la segunda pasada
  al archivo de `TRIVY_INFORME`, si se define. En el issue va en un bloque de código, recortado a
  60 000 caracteres (el cuerpo tiene tope).
- **P-04 — Quién falla.** `escanear` termina en verde si pudo escanear; `avisar` falla si hay
  vulnerabilidades, después de dejar el issue (E5).
- **P-05 — El issue se reconoce por la etiqueta `escaneo-imagen`**, no por el título: en un repo
  público cualquiera abre un issue, pero solo quien colabora le pone etiquetas. Se **asigna al dueño
  del repo** para que notifique. Las actualizaciones editan el cuerpo sin comentar, para no avisar lo
  mismo cada día.
- **P-06 — Probar con otra imagen (E9).** La corrida a mano acepta `imagen`; por defecto, la
  publicada. El valor se valida y entra por variable de entorno, y la imagen se analiza sin
  ejecutarla. **Solo un escaneo limpio de la imagen publicada cierra el issue**, así una prueba no
  cierra un aviso real.
- **P-07 — `escanear` corre también en los PR que tocan el escaneo** (`escanear.yml`,
  `despliegue/escaneo/**`, `despliegue/trivy.sh`), como en la SPEC-0019.
- **P-08 — Todos los días a las 11:23 UTC**, fuera del inicio de la hora, que es cuando más se
  atrasan las tareas programadas.
- **P-09 — Se escanea por digest.** Se descarga `main`, se toma su digest y se escanea ese, aunque
  entremedio se publique otra. El commit sale de la etiqueta OCI, validado como 40 hexadecimales.

## Permisos
| Trabajo | Corre en | `GITHUB_TOKEN` |
|---|---|---|
| `escanear` | calendario, a mano y PR filtrado | `contents: read` |
| `avisar` | calendario y a mano | `contents: read`, `issues: write` |

El informe pasa de un trabajo al otro como artefacto, con un día de retención. Las corridas van en
fila, sin cancelarse, para no abrir dos issues.

## Pruebas
- **Del workflow:** solo `avisar` escribe y no usa Docker; no corre en PR; no construye ni publica;
  acciones fijadas por SHA; mismo `trivy.sh`.
- **De los guiones, con dobles de `docker` y `gh`:** limpia, vulnerable y error (E1, E8); un solo
  issue aunque se repita (E6); cierra solo con la imagen publicada (E7, P-06); una entrada o una
  etiqueta OCI mal formada no llega al issue; el informe largo se recorta.

## Qué no se puede probar antes de integrar
El calendario, la corrida a mano y el issue solo existen con el archivo en `main`. Si algo falla ahí,
se arregla en un `fix/`.

## Validación manual (Alex), tras integrar
1. Actions → «Escanear» → *Run workflow* sin cambiar nada: verde y sin issue.
2. Con `imagen` = `debian:11.0-slim`: rojo, un issue asignado a ti y su notificación.
3. Repetirlo: sigue habiendo un solo issue.
4. Con `imagen` = `ghcr.io/alex-mk2/agentguard:no-existe`: rojo y el issue no cambia.
5. Sin cambiar nada: verde y el issue se cierra.
6. Al día siguiente, ver que hubo una corrida programada.

## Riesgos
- Una vulnerabilidad sin arreglo en el repo de paquetes queda sin aviso, igual que en el CI.
- A los 60 días sin actividad, GitHub desactiva la tarea: el silencio no prueba que esté sana.
