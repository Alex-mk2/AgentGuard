#!/usr/bin/env bash
# Genera al azar los secretos del despliegue con red aislada (SPEC-0008 D-05).
#
#   despliegue/red-aislada/preparar.sh
#
# Crea secretos/ (700) con un archivo por secreto. Si un archivo ya existe no lo toca: el token
# que ya se le entregó a un agente no cambia al volver a correrlo. Para rotar uno, se borra su
# archivo y se corre de nuevo. Nunca imprime un valor.
#
# Los archivos quedan en 644 dentro de un directorio 700: los leen los contenedores, que corren con
# otros usuarios (Postgres 999, AgentGuard y su broker 65532, curl 100), y el 700 impide que los lea otro
# usuario del host.
set -euo pipefail

dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/secretos"
umask 077
mkdir -p "$dir"
chmod 700 "$dir"

azar() { openssl rand -hex 32; }

crear() {  # crear <nombre> <valor>
  local archivo="$dir/$1"
  if [ -e "$archivo" ]; then
    echo "  $1: ya existe, se conserva"
  else
    printf '%s\n' "$2" > "$archivo"
    echo "  $1: creado"
  fi
  chmod 644 "$archivo"
}

echo "Secretos en $dir:"
crear agente_demo "$(azar)"
crear db_password "$(azar)"
# SPEC-0010: token de servicio entre `app` y `broker`, y el secreto de la acción de demostración
# (demo.eco_cabeceras), que solo recibe el broker.
crear broker_token "$(azar)"
crear demo_token "demo-$(azar)"
# SPEC-0012: token del agente de referencia (referencia.yml). El github_token del repo de pruebas
# NO se genera: es un token fine-grained real que pone quien corre la batería (D-03).
crear agente_referencia "$(azar)"
# La URL se arma con la contraseña que quedó en el disco, sea nueva o la de antes.
clave="$(head -n 1 "$dir/db_password")"
crear database_url "postgresql://agentguard:${clave}@db:5432/agentguard"
case "$(head -n 1 "$dir/database_url")" in
  *":${clave}@"*) ;;
  *) echo "database_url no usa la contraseña de db_password: borra database_url y corre de nuevo" >&2
     exit 1 ;;
esac
# Postgres guarda la contraseña al crear el volumen: si se rota db_password con el volumen ya
# creado, hay que bajar con `down -v` (borra los datos) o cambiarla también dentro de la base.
