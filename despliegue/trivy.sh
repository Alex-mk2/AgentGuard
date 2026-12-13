#!/usr/bin/env bash
# Criterio único de vulnerabilidades de una imagen: lo usan la capa `imagen` del CI y la
# publicación (SPEC-0019 E3).
#
#   despliegue/trivy.sh <imagen> [<imagen>...]
#
# La primera pasada lista HIGH y CRITICAL sin fallar; la segunda falla solo con las que tienen
# arreglo publicado. Trivy lee la imagen del Docker local.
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
  trivy image --quiet --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 "$imagen"
done
