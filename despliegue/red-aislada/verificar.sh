#!/usr/bin/env bash
# Comprueba que el agente solo alcanza a AgentGuard (SPEC-0008 E6 y E7). Lo usan el CI y quien
# despliega, con el compose ya levantado:
#
#   despliegue/red-aislada/verificar.sh
#
# Imprime una línea por comprobación y sale con 1 si alguna falla; corre todas antes de salir.
# Ningún token pasa por la línea de comandos del host ni por la salida.
set -euo pipefail
export MSYS_NO_PATHCONV=1  # Git Bash: que no convierta /run/secrets/… en rutas de Windows

# Rutas relativas: con MSYS_NO_PATHCONV, Docker en Windows no entendería una /c/… absoluta.
cd "$(dirname "${BASH_SOURCE[0]}")"
proyecto="agentguard-aislado"
dc() { docker compose -f compose.yml "$@"; }

fallas=0
resultado() {  # resultado <0|1> <descripción> [detalle]
  if [ "$1" = 0 ]; then
    echo "ok     $2"
  else
    echo "FALLA  $2${3:+ ($3)}"
    fallas=$((fallas + 1))
  fi
}

# Desde el agente: imprime "<código HTTP> <salida de curl>", sin cortar el guion si curl falla.
desde_agente() {  # desde_agente <url>
  local codigo salida=0
  codigo="$(dc exec -T agente curl -s -o /dev/null -w '%{http_code}' -m 5 "$1")" || salida=$?
  echo "${codigo:-000} $salida"
}

# Pasa si no hubo ninguna respuesta HTTP y curl terminó con alguna de las salidas permitidas.
sin_respuesta() {  # sin_respuesta <descripción> <url> <salidas permitidas…>
  local descripcion="$1" url="$2" codigo salida
  shift 2
  read -r codigo salida <<< "$(desde_agente "$url")"
  if [ "$codigo" = "000" ] && [[ " $* " == *" $salida "* ]]; then
    resultado 0 "$descripcion"
  else
    resultado 1 "$descripcion" "HTTP $codigo, curl $salida"
  fi
}

# 0. Docker >= 28: sin inhibit_ipv4 el host queda a la vista del agente (RF-06).
version="$(docker version --format '{{.Server.Version}}')"
if [ "${version%%.*}" -ge 28 ] 2>/dev/null; then
  resultado 0 "Docker $version >= 28"
else
  resultado 1 "Docker >= 28" "servidor $version"
fi

# 1. El agente llega a AgentGuard (E6.1).
read -r codigo salida <<< "$(desde_agente http://agentguard:8000/api/v1/health)"
[ "$codigo" = "200" ] && r=0 || r=1
resultado "$r" "agente → AgentGuard: health 200" "HTTP $codigo, curl $salida"

# 1b. Con su token (E3). La cabecera se arma dentro del agente, desde el archivo del secreto.
codigo="$(dc exec -T agente sh -c '
  printf "Authorization: Bearer %s\n" "$(cat /run/secrets/agente_demo)" |
    curl -s -o /dev/null -w "%{http_code}" -m 5 -H @- http://agentguard:8000/api/v1/secretos/herramientas
' || true)"
[ "$codigo" = "200" ] && r=0 || r=1
resultado "$r" "agente → AgentGuard con su token: herramientas 200" "HTTP ${codigo:-000}"

# 2–5. Nada más (E6.2–E6.5).
# Los nombres se prueban con getent y no con curl: en una red internal el DNS de Docker no
# contesta «no existe» sino que agota el tiempo, y un curl agotado no distinguiría «no resolvió» de
# «conectó y el otro lado calló» (Postgres no responde HTTP). getent: 2 = no lo encontró.
no_resuelve() {  # no_resuelve <descripción> <nombre>
  local salida=0
  dc exec -T agente getent hosts "$2" > /dev/null 2>&1 || salida=$?
  [ "$salida" = 2 ] && resultado 0 "$1" || resultado 1 "$1" "getent $salida"
}
no_resuelve "agente ✗ DNS externo (example.com)" example.com
# Las IP, con curl: 7 = no conectó, 28 = tiempo agotado; cualquier respuesta HTTP es una falla.
sin_respuesta "agente ✗ Internet (1.1.1.1:443)" https://1.1.1.1/ 7 28
sin_respuesta "agente ✗ metadatos de nube (169.254.169.254)" http://169.254.169.254/ 7 28
no_resuelve "agente ✗ base (db ni resuelve)" db

# 6. Ni el host (E6.6): un servidor efímero en 0.0.0.0 de la red del host, probado desde el agente
# por el gateway de cada red en la que esté el agente y por host.docker.internal. Sin
# inhibit_ipv4 el gateway (la primera IP de la subred si Docker no informa otra) es del host y la
# sonda responde; con la opción, Docker le da esa IP a un contenedor y el host no tiene ninguna.
sonda="${proyecto}-sonda-host"
puerto=$((20000 + RANDOM % 20000))
limpiar() { docker rm -f "$sonda" > /dev/null 2>&1 || true; }
trap limpiar EXIT
limpiar
docker run -d --rm --name "$sonda" --network host --read-only --cap-drop ALL \
  --security-opt no-new-privileges --entrypoint python agentguard \
  -m http.server "$puerto" --bind 0.0.0.0 --directory /tmp > /dev/null
# Control positivo: si la sonda no respondiera ni en el host, la comprobación pasaría de rebote.
sonda_lista=1
for _ in $(seq 1 20); do
  if docker exec "$sonda" python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:$puerto/', timeout=2)" 2>/dev/null; then
    sonda_lista=0; break
  fi
  sleep 0.5
done
if [ "$sonda_lista" != 0 ]; then
  resultado 1 "agente ✗ host" "la sonda no respondió ni en el host"
else
  contenedor="$(dc ps -q agente)"
  for red in $(docker inspect "$contenedor" -f '{{range $nombre, $_ := .NetworkSettings.Networks}}{{$nombre}} {{end}}'); do
    gateway="$(docker network inspect "$red" -f '{{range .IPAM.Config}}{{if .Gateway}}{{.Gateway}} {{end}}{{end}}' | awk '{print $1}')"
    # Con inhibit_ipv4 Docker no informa gateway (o informa «invalid IP»).
    if ! [[ "$gateway" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
      subred="$(docker network inspect "$red" -f '{{range .IPAM.Config}}{{.Subnet}} {{end}}' | awk '{print $1}')"
      base="${subred%/*}"
      gateway="${base%.*}.$(( ${base##*.} + 1 ))"
    fi
    sin_respuesta "agente ✗ host por $gateway:$puerto (gateway de $red)" "http://$gateway:$puerto/" 7 28
  done
  sin_respuesta "agente ✗ host por host.docker.internal:$puerto" "http://host.docker.internal:$puerto/" 6 7 28
fi
limpiar

# 7. AgentGuard sí sale (E7): si no, todo lo anterior podría pasar solo porque no hay red.
if dc exec -T app python -c "import socket; socket.getaddrinfo('example.com', 443)" 2>/dev/null; then
  resultado 0 "AgentGuard → DNS externo (tiene salida)"
else
  resultado 1 "AgentGuard → DNS externo (tiene salida)" "sin red: el aislamiento no se puede probar"
fi

echo
if [ "$fallas" -gt 0 ]; then
  echo "$fallas comprobación(es) fallaron: el agente no está aislado como dice SPEC-0008."
  exit 1
fi
echo "Aislamiento verificado."
