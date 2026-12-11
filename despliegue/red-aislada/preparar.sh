#!/usr/bin/env bash
# Genera al azar los secretos del despliegue con red aislada (SPEC-0008 D-05) y los certificados del
# canal entre `app` y `broker` (SPEC-0016).
#
#   despliegue/red-aislada/preparar.sh
#   despliegue/red-aislada/preparar.sh --renovar     # certificados nuevos, con la misma CA
#
# Crea secretos/ (700) con un archivo por secreto. Si un archivo ya existe no lo toca: el token
# que ya se le entregó a un agente no cambia al volver a correrlo. Para rotar uno, se borra su
# archivo y se corre de nuevo. Nunca imprime un valor.
#
# Los archivos quedan en 644 dentro de un directorio 700: los leen los contenedores, que corren con
# otros usuarios (Postgres 999, AgentGuard y su broker 65532, curl 100), y el 700 impide que los lea otro
# usuario del host. La clave de la CA (secretos/tls/ca/ca.key) se queda en 600 y no se monta en
# ningún contenedor.
set -euo pipefail
renovar="${1:-}"
if [ -n "$renovar" ] && [ "$renovar" != "--renovar" ]; then
  echo "Uso: preparar.sh [--renovar]" >&2
  exit 2
fi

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

# SPEC-0016: TLS mutuo entre `app` y `broker`. Los certificados los emite la propia imagen, sin red y
# con el usuario del host, que es el dueño de este directorio. Duran 90 días. `--renovar` los
# reescribe sobre los mismos archivos: así los contenedores los toman sin reiniciar. No borrarlos
# para renovar: un archivo nuevo no se ve a través del que ya está montado.
en_la_imagen() {  # en_la_imagen <argumentos de python…>: con secretos/tls montado en /salida
  local montaje="$dir/tls"
  command -v cygpath > /dev/null && montaje="$(cygpath -m "$montaje")"  # Git Bash en Windows
  MSYS_NO_PATHCONV=1 docker run --rm --network none --read-only --cap-drop ALL \
    --security-opt no-new-privileges --user "$(id -u):$(id -g)" -v "$montaje:/salida" \
    agentguard python "$@"
}
emitir() {  # emitir <opciones extra de app.pki…>
  en_la_imagen -m app.pki emitir --salida /salida --nombre broker "$@"
}
mkdir -p "$dir/tls"
if ! docker run --rm --network none agentguard python -c "import app.pki" > /dev/null 2>&1; then
  (cd "$dir/../../.." && docker build -t agentguard .)
fi
hay_broker=""; [ -s "$dir/tls/broker/cert.pem" ] && hay_broker=si
hay_app=""; [ -s "$dir/tls/app/cert.pem" ] && hay_app=si
if [ -n "$renovar" ] || [ -z "$hay_broker$hay_app" ]; then
  emitir
elif [ -z "$hay_broker" ]; then
  emitir --solo servidor
elif [ -z "$hay_app" ]; then
  emitir --solo cliente
else
  echo "  tls: ya existen los certificados, se conservan"
fi
# Los permisos se ajustan desde un contenedor y no con chmod: en Windows, un archivo creado por un
# contenedor guarda sus permisos de Linux y el chmod del host no los cambia.
en_la_imagen -c '
import pathlib
for carpeta in ("broker", "app"):
    pathlib.Path("/salida", carpeta).chmod(0o755)
    for archivo in pathlib.Path("/salida", carpeta).glob("*.pem"):
        archivo.chmod(0o644)
'
