#!/usr/bin/env bash
# SPEC-0020: deja el resultado de un escaneo en un único issue.
#
#   despliegue/escaneo/avisar.sh <informe>
#
# Lee RESULTADO, IMAGEN, DIGEST, COMMIT, IMAGEN_PUBLICADA, URL_CORRIDA, GITHUB_REPOSITORY,
# GITHUB_REPOSITORY_OWNER y GH_TOKEN. Con `vulnerable` abre o actualiza el issue y falla; con
# `limpia` cierra el que haya, solo si lo escaneado es la imagen publicada.
set -euo pipefail
if [ "$#" -ne 1 ]; then
  echo "Uso: avisar.sh <informe>" >&2
  exit 2
fi
informe=$1
# Solo quien colabora pone etiquetas: un issue ajeno con el mismo título no se confunde (P-05).
etiqueta=escaneo-imagen
tope=60000

abierto=$(gh issue list --repo "$GITHUB_REPOSITORY" --label "$etiqueta" --state open \
  --limit 1 --json number --jq '.[0].number // empty')

case $RESULTADO in
  limpia)
    if [ "$IMAGEN" != "$IMAGEN_PUBLICADA" ]; then
      echo "Limpia, pero no es la imagen publicada: el issue no se toca"
    elif [ -n "$abierto" ]; then
      gh issue close "$abierto" --repo "$GITHUB_REPOSITORY" \
        --comment "El escaneo de \`$DIGEST\` salió limpio: $URL_CORRIDA"
    else
      echo "Limpia y sin issue abierto"
    fi
    exit 0
    ;;
  vulnerable) ;;
  *)
    echo "Resultado desconocido: no se toca el issue" >&2
    exit 2
    ;;
esac

titulo="Vulnerabilidades en la imagen publicada"
if [ "$IMAGEN" != "$IMAGEN_PUBLICADA" ]; then titulo="[prueba] Vulnerabilidades en $IMAGEN"; fi

cuerpo=$(mktemp)
{
  cat <<EOF
El escaneo programado encontró vulnerabilidades HIGH o CRITICAL **con arreglo**.

- Imagen: \`$IMAGEN\`
- Digest: \`$DIGEST\`
- Commit: \`$COMMIT\`
- Corrida: $URL_CORRIDA

Se corrige en un \`fix/\`; al integrarlo se publica la imagen nueva. Este issue se cierra solo cuando
un escaneo sale limpio. Más en el README, «Imagen publicada».

~~~~text
EOF
  # Por líneas y contando bytes: el cuerpo de un issue tiene tope y el informe usa UTF-8.
  LC_ALL=C awk -v tope="$tope" '{ n += length($0) + 1; if (n > tope) exit; print }' "$informe"
  echo "~~~~"
  if [ "$(wc -c <"$informe")" -gt "$tope" ]; then
    echo
    echo "Informe recortado: el completo está en la corrida."
  fi
} >"$cuerpo"

gh label create "$etiqueta" --repo "$GITHUB_REPOSITORY" --force --color b60205 \
  --description "Aviso del escaneo de la imagen publicada"
if [ -n "$abierto" ]; then
  # Editar no notifica: el mismo aviso no llega cada día.
  gh issue edit "$abierto" --repo "$GITHUB_REPOSITORY" --title "$titulo" --body-file "$cuerpo"
else
  gh issue create --repo "$GITHUB_REPOSITORY" --title "$titulo" --body-file "$cuerpo" \
    --label "$etiqueta" --assignee "$GITHUB_REPOSITORY_OWNER"
fi

echo "::error::La imagen $DIGEST tiene vulnerabilidades con arreglo publicado"
exit 1
