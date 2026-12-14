#!/usr/bin/env bash
# Criterio único de vulnerabilidades de una imagen: lo usan la capa `imagen` del CI, la publicación
# (SPEC-0019 E3) y el escaneo programado (SPEC-0020).
#
#   despliegue/trivy.sh <imagen> [<imagen>...]
#
# La primera pasada lista HIGH y CRITICAL sin fallar; la segunda falla solo con las que tienen
# arreglo publicado. Trivy lee la imagen del Docker local.
#
# Sale con 3 si las hay: Trivy usa 1 cuando no pudo escanear, y no es lo mismo (SPEC-0020 E8).
# Con TRIVY_INFORME=<archivo>, esa segunda lista se copia además ahí, sin la tabla resumen: en una
# imagen de Python es una fila por paquete y taparía los hallazgos.
set -euo pipefail
if [ "$#" -eq 0 ]; then
  echo "Uso: trivy.sh <imagen> [<imagen>...]" >&2
  exit 2
fi

trivy() {
  docker run --rm -v /var/run/docker.sock:/var/run/docker.sock aquasec/trivy:0.76.2 "$@"
}

for imagen in "$@"; do
  trivy image --quiet --severity HIGH,CRITICAL --exit-code 0 "$imagen"
  trivy image --quiet --severity HIGH,CRITICAL --ignore-unfixed --exit-code 3 \
    ${TRIVY_INFORME:+--table-mode=detailed} "$imagen" |
    tee -a "${TRIVY_INFORME:-/dev/null}"
done
