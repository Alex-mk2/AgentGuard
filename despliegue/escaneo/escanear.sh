#!/usr/bin/env bash
# SPEC-0020: descarga una imagen y la escanea con el criterio de `despliegue/trivy.sh`.
#
#   despliegue/escaneo/escanear.sh <imagen> <informe>
#
# Deja en GITHUB_OUTPUT `resultado` (limpia o vulnerable), `imagen`, `digest` y `commit`, y en
# <informe> las vulnerabilidades con arreglo. Si no se pudo escanear, falla sin dar resultado (E8).
set -euo pipefail
if [ "$#" -ne 2 ]; then
  echo "Uso: escanear.sh <imagen> <informe>" >&2
  exit 2
fi
imagen=$1
informe=$2

# La imagen puede venir de una corrida a mano: solo un nombre de imagen, sin opciones ni espacios.
if ! [[ $imagen =~ ^[a-z0-9][a-z0-9._/:-]*(:[A-Za-z0-9._-]+)?(@sha256:[0-9a-f]{64})?$ ]]; then
  echo "Nombre de imagen no válido" >&2
  exit 2
fi

docker pull --quiet "$imagen"

# Se escanea por digest: si entremedio se publica otra, el informe sigue hablando de esta (P-09).
repositorio=${imagen%@*}
if [[ ${repositorio##*/} == *:* ]]; then repositorio=${repositorio%:*}; fi
digests=$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$imagen")
referencia=$(grep -F -m1 "$repositorio@" <<<"$digests" || head -n1 <<<"$digests")
digest=${referencia##*@}
if ! [[ $digest =~ ^sha256:[0-9a-f]{64}$ ]]; then
  echo "La imagen descargada no tiene digest" >&2
  exit 1
fi

# La etiqueta la escribe quien construyó la imagen: solo vale si es un commit.
commit=$(docker image inspect \
  --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$referencia")
if ! [[ $commit =~ ^[0-9a-f]{40}$ ]]; then commit=desconocido; fi

echo "Revisando $referencia (commit $commit)"
: >"$informe"
codigo=0
TRIVY_INFORME="$informe" "$(dirname "$0")/../trivy.sh" "$referencia" || codigo=$?
case $codigo in
  0) resultado=limpia ;;
  3) resultado=vulnerable ;;
  *)
    echo "::error::No se pudo escanear (código $codigo): no se sabe si la imagen está sana"
    exit 1
    ;;
esac

{
  echo "resultado=$resultado"
  echo "imagen=$imagen"
  echo "digest=$digest"
  echo "commit=$commit"
} >>"$GITHUB_OUTPUT"
echo "Imagen \`$digest\` (commit \`$commit\`): **$resultado**" >>"${GITHUB_STEP_SUMMARY:-/dev/null}"
echo "Resultado: $resultado"
