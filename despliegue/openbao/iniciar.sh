#!/usr/bin/env bash
# SPEC-0011 E13: prepara un OpenBao de DESARROLLO para el broker aparte.
#
#   Compose de desarrollo (override de ejemplo):
#     docker compose up -d openbao && despliegue/openbao/iniciar.sh && docker compose up -d broker
#   Red aislada (despliegue/red-aislada/gestor.yml):
#     despliegue/openbao/iniciar.sh --red-aislada
#
# 1. Activa KV v2 en `agentguard/` y AppRole.
# 2. Crea la política `agentguard-broker`: solo lectura sobre `agentguard/data/*`.
# 3. Crea el rol (token de 15 min, máximo 1 h; secret_id de 24 h).
# 4. Deja role_id y secret_id en vault_role_id y vault_secret_id (ignorados por git): en secrets/ o,
#    con --red-aislada, en despliegue/red-aislada/secretos/.
# 5. Copia al gestor los secretos que ya había: los AGENTGUARD_SECRETO_* de .env.broker o, con
#    --red-aislada, secretos/demo_token. Por stdin, nunca por argumentos; nunca los imprime.
#
# AVISO: el modo desarrollo guarda todo EN MEMORIA, sin sellar y con el token raíz en el log. No es
# para producción. Al reiniciar el contenedor se pierde todo: hay que volver a correr este script.
# Pasadas 24 h el secret_id vence y el broker queda «sin acceso» hasta correrlo de nuevo.
set -euo pipefail
export MSYS_NO_PATHCONV=1  # Git Bash: que no convierta rutas dentro del contenedor

raiz="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$raiz"

if [ "${1:-}" = "--red-aislada" ]; then
  dc=(docker compose -f despliegue/red-aislada/compose.yml -f despliegue/red-aislada/gestor.yml)
  destino="despliegue/red-aislada/secretos"
  permisos=644  # los lee el broker (65532) dentro de un directorio 700, como los de preparar.sh
else
  dc=(docker compose)
  destino="secrets"
  permisos=600
fi

# El modo dev imprime el token raíz al arrancar; no se guarda en ningún archivo.
token="$("${dc[@]}" logs openbao 2>/dev/null | sed -n 's/.*Root Token: *//p' | tail -n 1 | tr -d '\r')"
if [ -z "$token" ]; then
  echo "No encontré el token raíz en el log de openbao. ¿Está en marcha? (${dc[*]} up -d openbao)" >&2
  exit 1
fi

bao() {
  "${dc[@]}" exec -T -e BAO_ADDR=http://127.0.0.1:8200 -e BAO_TOKEN="$token" openbao bao "$@"
}

# Puede tardar unos segundos en aceptar peticiones después de arrancar.
for _ in $(seq 1 20); do
  bao status > /dev/null 2>&1 && break
  sleep 0.5
done

bao secrets enable -path=agentguard kv-v2 > /dev/null 2>&1 || echo "· KV v2 en agentguard/ ya estaba activo"
bao auth enable approle > /dev/null 2>&1 || echo "· AppRole ya estaba activo"

printf '%s\n' 'path "agentguard/data/*" { capabilities = ["read"] }' |
  bao policy write agentguard-broker - > /dev/null
bao write auth/approle/role/agentguard-broker \
  token_policies=agentguard-broker token_ttl=15m token_max_ttl=1h secret_id_ttl=24h > /dev/null

umask 077
mkdir -p "$destino"
bao read -field=role_id auth/approle/role/agentguard-broker/role-id | tr -d '\r' > "$destino/vault_role_id"
bao write -f -field=secret_id auth/approle/role/agentguard-broker/secret-id | tr -d '\r' \
  > "$destino/vault_secret_id"
chmod "$permisos" "$destino/vault_role_id" "$destino/vault_secret_id"
echo "✓ AppRole listo: $destino/vault_role_id y $destino/vault_secret_id"

copiar() {  # copiar <nombre>; el valor llega por stdin
  bao kv put "agentguard/$1" valor=- > /dev/null
  echo "✓ $1 copiado al gestor"
}

if [ "${1:-}" = "--red-aislada" ]; then
  if [ -f "$destino/demo_token" ]; then
    head -n 1 "$destino/demo_token" | tr -d '\r\n' | copiar demo_token
  fi
elif [ -f .env.broker ]; then
  copiados=0
  while IFS= read -r linea || [ -n "$linea" ]; do
    linea="${linea%$'\r'}"
    case "$linea" in AGENTGUARD_SECRETO_*=?*) ;; *) continue ;; esac
    variable="${linea%%=*}"
    nombre="$(printf '%s' "${variable#AGENTGUARD_SECRETO_}" | tr '[:upper:]' '[:lower:]')"
    printf '%s' "${linea#*=}" | copiar "$nombre"
    copiados=$((copiados + 1))
  done < .env.broker
  [ "$copiados" -gt 0 ] || echo "· .env.broker no tiene AGENTGUARD_SECRETO_* para copiar"
fi
echo "Listo. Con SECRETOS_FUENTE=vault, el broker ignora los AGENTGUARD_SECRETO_* del entorno."
