#!/usr/bin/env bash
# Publica en GHCR la imagen que ya pasó las comprobaciones (SPEC-0019).
#
#   publicar.sh subir <imagen-local>   # sube sha-<commit> y deja `imagen` y `digest` como salidas
#   publicar.sh mover-main <digest>    # apunta `main` a ese digest, si el commit sigue en la punta
#
# Lee GITHUB_REPOSITORY, GITHUB_SHA, GITHUB_ACTOR y GH_TOKEN (el GITHUB_TOKEN de la corrida).
# El token nunca va en la línea de comandos.
set -euo pipefail

: "${GITHUB_REPOSITORY:?}" "${GITHUB_SHA:?}" "${GITHUB_ACTOR:?}" "${GH_TOKEN:?}"

repositorio="${GITHUB_REPOSITORY,,}" # GHCR solo admite minúsculas
imagen="ghcr.io/$repositorio"
tipos="application/vnd.oci.image.manifest.v1+json, application/vnd.oci.image.index.v1+json"
tipos="$tipos, application/vnd.docker.distribution.manifest.v2+json"
tipos="$tipos, application/vnd.docker.distribution.manifest.list.v2+json"

temporal="$(mktemp -d)"
trap 'rm -rf "$temporal"' EXIT

fallar() {
  echo "::error::$*" >&2
  exit 1
}

# Digest que tiene una etiqueta en el registro; vacío si no existe (404). Cualquier otra respuesta
# corta: ante la duda no se sube ni se sobrescribe nada (RF-04).
digest_de() {
  local etiqueta="$1" estado token digest
  estado="$(printf 'user = "%s:%s"\n' "$GITHUB_ACTOR" "$GH_TOKEN" |
    curl -sS -K - -o "$temporal/token.json" -w '%{http_code}' \
      "https://ghcr.io/token?service=ghcr.io&scope=repository:$repositorio:pull,push")"
  [ "$estado" = "200" ] || fallar "El registro no entregó un token (HTTP $estado)"
  token="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["token"])' \
    "$temporal/token.json")"

  estado="$(printf 'header = "Authorization: Bearer %s"\n' "$token" |
    curl -sS -K - --head -o "$temporal/cabeceras" -w '%{http_code}' -H "Accept: $tipos" \
      "https://ghcr.io/v2/$repositorio/manifests/$etiqueta")"
  case "$estado" in
    404) return 0 ;;
    200) ;;
    *) fallar "No se pudo consultar la etiqueta $etiqueta (HTTP $estado)" ;;
  esac
  digest="$(tr -d '\r' <"$temporal/cabeceras" |
    awk 'tolower($1) == "docker-content-digest:" { print $2 }')"
  [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || fallar "El registro no informó el digest de $etiqueta"
  echo "$digest"
}

iniciar_sesion() {
  printf '%s' "$GH_TOKEN" | docker login ghcr.io -u "$GITHUB_ACTOR" --password-stdin
}

subir() {
  local local_="$1" etiqueta="sha-$GITHUB_SHA" digest
  iniciar_sesion
  digest="$(digest_de "$etiqueta")"
  if [ -n "$digest" ]; then
    echo "::notice::$etiqueta ya está publicada: no se sobrescribe"
  else
    docker tag "$local_" "$imagen:$etiqueta"
    docker push "$imagen:$etiqueta"
    digest="$(digest_de "$etiqueta")"
    [ -n "$digest" ] || fallar "La imagen subida no aparece en el registro"
  fi
  {
    echo "imagen=$imagen"
    echo "digest=$digest"
  } >>"${GITHUB_OUTPUT:-/dev/stdout}"
}

mover_main() {
  local digest="$1" punta publicado
  [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || fallar "Digest no válido"
  # Una corrida atrasada o repetida no devuelve `main` a un commit anterior (RF-04).
  punta="$(gh api "repos/$GITHUB_REPOSITORY/git/ref/heads/main" --jq .object.sha)"
  if [ "$punta" != "$GITHUB_SHA" ]; then
    echo "::notice::main del repo ya avanzó a $punta: la etiqueta main no se mueve"
    return 0
  fi
  iniciar_sesion
  # --prefer-index=false copia el manifiesto tal cual; sin eso buildx lo envuelve en un índice y
  # `main` quedaría con otro digest, sin atestación.
  docker buildx imagetools create --prefer-index=false -t "$imagen:main" "$imagen@$digest"
  publicado="$(digest_de main)"
  [ "$publicado" = "$digest" ] || fallar "main quedó en $publicado y se esperaba $digest"
}

case "${1:-}" in
  subir) subir "${2:?Falta la imagen local}" ;;
  mover-main) mover_main "${2:?Falta el digest}" ;;
  *)
    echo "Uso: publicar.sh subir <imagen-local> | mover-main <digest>" >&2
    exit 2
    ;;
esac
