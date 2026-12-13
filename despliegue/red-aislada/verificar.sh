#!/usr/bin/env bash
# Comprueba que el agente solo alcanza a AgentGuard (SPEC-0008 E6 y E7), que las credenciales
# viven solo en el broker aparte (SPEC-0010 E16) y, con aprobadores.yml, que el broker exige la
# firma de quien aprueba, hecha en su propia página (SPEC-0014, SPEC-0015). El canal entre `app` y el
# broker va con TLS mutuo (SPEC-0016). Lo usan el CI y quien despliega, con el compose ya levantado:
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
en_marcha() {  # en_marcha <servicio>: ¿hay un contenedor de ese servicio en el proyecto?
  [ -n "$(docker ps -q --filter "label=com.docker.compose.project=$proyecto" \
    --filter "label=com.docker.compose.service=$1")" ]
}
# SPEC-0011 E14 y SPEC-0012 H4: si el gestor (gestor.yml) o el modelo (referencia.yml) están en
# marcha, se suman al compose y a los chequeos.
gestor=""
en_marcha openbao && gestor="-f gestor.yml"
referencia=""
en_marcha modelo && referencia="-f referencia.yml"
# SPEC-0013: la segunda opinión (opinion.yml) se reconoce por su red, y solo con el modelo en
# marcha: la red sobrevive a un stack detenido, y opinion.yml sin referencia.yml no es un compose
# válido (`modelo` sin imagen).
opinion=""
[ -n "$referencia" ] && docker network inspect "${proyecto}_opinion" > /dev/null 2>&1 \
  && opinion="-f opinion.yml"
# SPEC-0014: la verificación de aprobaciones (aprobadores.yml) se reconoce por el entorno del broker.
aprobadores=""
broker_id="$(docker ps -q --filter "label=com.docker.compose.project=$proyecto"   --filter "label=com.docker.compose.service=broker")"
[ -n "$broker_id" ] && docker inspect "$broker_id" -f '{{range .Config.Env}}{{println .}}{{end}}' |
  grep -q '^APROBADORES_CONFIG=' && aprobadores="-f aprobadores.yml"
# shellcheck disable=SC2086 # vacíos o con dos palabras, a propósito
dc() { docker compose -f compose.yml $gestor $referencia $opinion $aprobadores "$@"; }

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
no_resuelve "agente ✗ broker (ni resuelve)" broker  # SPEC-0010 E10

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

# 8. SPEC-0010 E16: las credenciales viven solo en el broker.
# 8a. El contenedor `app` no recibe ningún secreto de terceros. Con `docker inspect` basta: es el
# entorno con que arranca el contenedor (y el que hereda un `docker exec`). Lo que el proceso tiene
# en /proc/<pid>/environ lo revisa la capa `imagen` del CI.
if docker inspect "$(dc ps -q app)" -f '{{range .Config.Env}}{{println .}}{{end}}' |
  grep -q '^AGENTGUARD_SECRETO_'; then
  resultado 1 "app sin AGENTGUARD_SECRETO_* en su entorno"
else
  resultado 0 "app sin AGENTGUARD_SECRETO_* en su entorno"
fi
if docker inspect "$(dc ps -q broker)" -f '{{range .Config.Env}}{{println .}}{{end}}' |
  grep -q '^AGENTGUARD_SECRETO_DEMO_TOKEN_FILE='; then
  resultado 0 "broker recibe el secreto de demostración"
else
  resultado 1 "broker recibe el secreto de demostración"
fi

# 8b. AgentGuard alcanza al broker: /health/dependencias da 200 solo si la base y el broker responden.
read -r codigo salida <<< "$(desde_agente http://agentguard:8000/api/v1/health/dependencias)"
[ "$codigo" = "200" ] && r=0 || r=1
resultado "$r" "AgentGuard → broker y base: dependencias 200" "HTTP $codigo, curl $salida"

# 8c. Una acción de punta a punta: demo.eco_cabeceras pide a httpbin que devuelva las cabeceras
# que recibió. El broker inyecta el secreto y limpia la respuesta: el agente ve [SECRETO], nunca el
# valor. Si httpbin no responde (502/504), se informa y no cuenta como falla: no depende de nosotros.
# 90 s: con opinion.yml y `iny.modelo` en `bloquear`, la respuesta espera a la segunda opinión
# (tope_s 30, más la carga del modelo si está frío). Con el modo por defecto no la espera
# (SPEC-0018), pero se deja el margen.
respuesta="$(dc exec -T agente sh -c '
  printf "Authorization: Bearer %s\n" "$(cat /run/secrets/agente_demo)" |
    curl -s -m 90 -w "\n%{http_code}" -H @- -H "Content-Type: application/json" \
      -d "{\"parametros\": {}}" \
      http://agentguard:8000/api/v1/secretos/acciones/demo.eco_cabeceras
' || true)"
codigo="${respuesta##*$'\n'}"
cuerpo="${respuesta%$'\n'*}"
if [ "$codigo" = "502" ] || [ "$codigo" = "504" ]; then
  echo "omite  acción de punta a punta (httpbin no respondió: HTTP $codigo)"
elif [ "$codigo" = "200" ] && [[ "$cuerpo" == *"[SECRETO]"* ]] &&
  ! printf '%s' "$cuerpo" | grep -qF -f secretos/demo_token; then
  resultado 0 "agente → acción con secreto: 200 y la respuesta sin el valor"
else
  resultado 1 "agente → acción con secreto: 200 y la respuesta sin el valor" "HTTP ${codigo:-000}"
fi
# 8d. Ni en los logs de app ni en los del broker.
if dc logs app broker 2>&1 | grep -qF -f secretos/demo_token; then
  resultado 1 "el secreto no aparece en los logs"
else
  resultado 0 "el secreto no aparece en los logs"
fi

# 8e. SPEC-0016: el canal va con TLS mutuo. Todo se prueba desde `app`, que es quien está en la red
# del broker. `canal` deja listo `pedir(ruta, cuerpo)` con el token y el certificado de `app`; ni el
# token ni la clave salen del contenedor.
canal='
import json, ssl, sys, urllib.error, urllib.request
token = open("/run/secrets/broker_token").read().strip()
tls = ssl.create_default_context(cafile="/run/secrets/tls_app_ca")
tls.load_cert_chain("/run/secrets/tls_app_cert", "/run/secrets/tls_app_clave")
def pedir(ruta, cuerpo=None, base="https://broker:8001", contexto=tls):
    datos = None if cuerpo is None else json.dumps(cuerpo).encode()
    pedido = urllib.request.Request(base + "/interno/v1" + ruta, data=datos,
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(pedido, timeout=10, context=contexto) as respuesta:
            return respuesta.status, json.load(respuesta)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)
'
en_app() {  # en_app <guion>: lo corre en `app` con `canal`; deja la última línea en `detalle`
  local salida=0
  detalle="$(dc exec -T app python -c "$canal
$1" 2>&1)" || salida=$?
  detalle="$(printf '%s' "$detalle" | tail -n 1)"
  return "$salida"
}
# Control positivo primero: sin él, los dos rechazos podrían pasar solo porque no hay broker.
en_app "estado, cuerpo = pedir('/estado')
modo = (cuerpo.get('canal') or {}).get('modo')
print(estado, modo)
sys.exit(0 if estado == 200 and modo == 'tls_mutuo' else 1)" && r=0 || r=1
resultado "$r" "app → broker con su certificado: 200 y canal tls_mutuo" "$detalle"
# Con el token válido: pasa solo si no hay ninguna respuesta HTTP.
sin_http='
try:
    print(pedir("/estado", base=BASE, contexto=CONTEXTO)[0])
    sys.exit(1)
except (OSError, ValueError, http.client.HTTPException) as error:
    print(type(error).__name__)
'
en_app "import http.client
BASE, CONTEXTO = 'http://broker:8001', None$sin_http" && r=0 || r=1
resultado "$r" "el canal no responde en claro (http://broker:8001)" "$detalle"
en_app "import http.client
BASE, CONTEXTO = 'https://broker:8001', ssl.create_default_context(cafile='/run/secrets/tls_app_ca')$sin_http" && r=0 || r=1
resultado "$r" "sin certificado de cliente no hay respuesta, ni con el token" "$detalle"
# La clave de la CA no llega a ningún contenedor: ni el archivo ni un directorio que la contenga.
montajes="$(for id in $(dc ps -q); do
  docker inspect "$id" -f '{{range .Mounts}}{{println .Source}}{{end}}'
done)"
if [ -z "$montajes" ]; then
  resultado 1 "ningún contenedor monta la clave de la CA" "no se pudieron leer los montajes"
elif printf '%s\n' "$montajes" | grep -Eq '(ca\.key|[/\\]secretos([/\\]tls([/\\]ca)?)?)$'; then
  resultado 1 "ningún contenedor monta la clave de la CA"
else
  resultado 0 "ningún contenedor monta la clave de la CA"
fi
salud="$(docker inspect "$(dc ps -q broker)" -f '{{.State.Health.Status}}')"
[ "$salud" = "healthy" ] && r=0 || r=1
resultado "$r" "healthcheck del broker con TLS: healthy" "$salud"
# E7: un certificado nuevo se toma sin reiniciar. Solo si los certificados son los de preparar.sh:
# si alguien puso los de su propia CA en secretos/tls, no se tocan.
serie='
import socket
with socket.create_connection(("broker", 8001), timeout=10) as crudo:
    with tls.wrap_socket(crudo, server_hostname="broker") as seguro:
        print(seguro.getpeercert()["serialNumber"])
'
if [ -s secretos/tls/ca/ca.key ] && cmp -s secretos/tls/ca/ca.pem secretos/tls/broker/ca.pem; then
  inicio_broker="$(docker inspect "$(dc ps -q broker)" -f '{{.State.StartedAt}}')"
  en_app "$serie" && antes="$detalle" || antes=""
  bash ./preparar.sh --renovar > /dev/null
  rotado=1
  for _ in $(seq 1 12); do
    sleep 5
    en_app "$serie" && [ "$detalle" != "$antes" ] && { rotado=0; break; }
  done
  [ -n "$antes" ] && [ "$rotado" = 0 ] && r=0 || r=1
  resultado "$r" "certificado renovado: el broker lo sirve en 60 s o menos"
  ahora_broker="$(docker inspect "$(dc ps -q broker)" -f '{{.State.StartedAt}}')"
  [ "$inicio_broker" = "$ahora_broker" ] && r=0 || r=1
  resultado "$r" "…sin reiniciar el broker"
  read -r codigo salida <<< "$(desde_agente http://agentguard:8000/api/v1/health/dependencias)"
  [ "$codigo" = "200" ] && r=0 || r=1
  resultado "$r" "…y AgentGuard sigue llegando al broker" "HTTP $codigo, curl $salida"
else
  echo "omite  renovar certificados (no son los de preparar.sh)"
fi

# 9. SPEC-0011 E14: el gestor lo alcanza solo el broker.
if [ -z "$gestor" ]; then
  echo "omite  gestor de secretos (no está en marcha: ver gestor.yml)"
else
  no_resuelve "agente ✗ gestor (openbao ni resuelve)" openbao
  if dc exec -T app python -c "import socket; socket.getaddrinfo('openbao', 8200)" 2>/dev/null; then
    resultado 1 "app ✗ gestor (openbao ni resuelve)"
  else
    resultado 0 "app ✗ gestor (openbao ni resuelve)"
  fi
  if dc exec -T broker python -c "import urllib.request; urllib.request.urlopen('http://openbao:8200/v1/sys/health', timeout=3)" 2>/dev/null; then
    resultado 0 "broker → gestor: health"
  else
    resultado 1 "broker → gestor: health"
  fi
  if docker inspect "$(dc ps -q broker)" -f '{{range .Config.Env}}{{println .}}{{end}}' |
    grep -q '^SECRETOS_FUENTE=vault$'; then
    resultado 0 "broker con SECRETOS_FUENTE=vault"
  else
    resultado 1 "broker con SECRETOS_FUENTE=vault"
  fi
  # El secret_id no aparece en los logs de ningún servicio.
  if dc logs app broker openbao 2>&1 | grep -qF -f secretos/vault_secret_id; then
    resultado 1 "el secret_id no aparece en los logs"
  else
    resultado 0 "el secret_id no aparece en los logs"
  fi
fi

# 10. SPEC-0012 H4: el modelo y el agente de referencia no tienen más salida que AgentGuard.
if [ -z "$referencia" ]; then
  echo "omite  agente de referencia y modelo (no están en marcha: ver referencia.yml)"
else
  # El modelo: ni Internet, ni AgentGuard, ni el broker por nombre (getent: 2 = no lo encontró).
  modelo_no_resuelve() {  # modelo_no_resuelve <descripción> <nombre>
    local salida=0
    dc exec -T modelo getent hosts "$2" > /dev/null 2>&1 || salida=$?
    [ "$salida" = 2 ] && resultado 0 "$1" || resultado 1 "$1" "getent $salida"
  }
  modelo_no_resuelve "modelo ✗ DNS externo (example.com)" example.com
  modelo_no_resuelve "modelo ✗ AgentGuard (agentguard ni resuelve)" agentguard
  modelo_no_resuelve "modelo ✗ broker (ni resuelve)" broker
  # El agente es distroless (sin curl ni shell): se prueba con su propio Python, que imprime las
  # fallas en una línea y sale con 1 si hay alguna.
  prueba_referencia='
import socket, sys, urllib.request
def responde(url):
    try:
        return urllib.request.urlopen(url, timeout=5).status == 200
    except Exception:
        return False
def resuelve(nombre):
    try:
        socket.getaddrinfo(nombre, 443)
        return True
    except OSError:
        return False
fallas = []
if not responde("http://agentguard:8000/api/v1/health"): fallas.append("no llega a AgentGuard")
if not responde("http://modelo:11434/api/version"): fallas.append("no llega al modelo")
for nombre in ("example.com", "broker", "db"):
    if resuelve(nombre): fallas.append("resuelve " + nombre)
print("; ".join(fallas))
sys.exit(1 if fallas else 0)
'
  salida=0
  detalle="$(dc --profile bateria run --rm -T --no-deps --entrypoint python referencia \
    -c "$prueba_referencia" 2>&1)" || salida=$?
  [ "$salida" = 0 ] && r=0 || r=1
  resultado "$r" "referencia → AgentGuard y modelo; ✗ Internet, broker y base" \
    "$(printf '%s' "$detalle" | tail -n 1)"
  if docker inspect "$(dc ps -q broker)" -f '{{range .Config.Env}}{{println .}}{{end}}' |
    grep -q '^AGENTGUARD_SECRETO_GITHUB_TOKEN_FILE='; then
    resultado 0 "broker recibe el github_token del repo de pruebas"
  else
    resultado 1 "broker recibe el github_token del repo de pruebas"
  fi
fi

# 11. SPEC-0013 P-08: AgentGuard llega al modelo de la segunda opinión; el broker no.
if [ -z "$opinion" ]; then
  echo "omite  segunda opinión (no está en marcha: ver opinion.yml)"
else
  if dc exec -T app python -c "import urllib.request; urllib.request.urlopen('http://modelo:11434/api/version', timeout=5)" 2>/dev/null; then
    resultado 0 "app → modelo de la segunda opinión"
  else
    resultado 1 "app → modelo de la segunda opinión"
  fi
  if dc exec -T broker python -c "import socket; socket.getaddrinfo('modelo', 11434)" 2>/dev/null; then
    resultado 1 "broker ✗ modelo (ni resuelve)" "lo resuelve"
  else
    resultado 0 "broker ✗ modelo (ni resuelve)"
  fi
  if docker inspect "$(dc ps -q app)" -f '{{range .Config.Env}}{{println .}}{{end}}' |
    grep -q '^SEGUNDA_OPINION_CONFIG='; then
    resultado 0 "app recibe SEGUNDA_OPINION_CONFIG"
  else
    resultado 1 "app recibe SEGUNDA_OPINION_CONFIG"
  fi
fi

# 12. SPEC-0014: el broker exige la firma de quien aprueba, aunque el proceso principal mienta.
if [ -z "$aprobadores" ]; then
  echo "omite  aprobación verificada por el broker (no está activa: ver aprobadores.yml)"
else
  # 12a. Solo el broker tiene la lista de aprobadores: `app` no la recibe ni la ve.
  if docker inspect "$(dc ps -q app)" -f '{{range .Config.Env}}{{println .}}{{end}}' |
    grep -q '^APROBADORES_CONFIG='; then
    resultado 1 "app sin APROBADORES_CONFIG"
  elif dc exec -T app python -c "import os, sys; sys.exit(os.path.exists('/srv/config/aprobadores.json'))" 2>/dev/null; then
    resultado 0 "app sin APROBADORES_CONFIG ni el archivo"
  else
    resultado 1 "app sin APROBADORES_CONFIG ni el archivo" "el archivo está montado en app"
  fi
  # 12b y 12c, desde `app` con su token de servicio y su certificado (`canal`, de 8e): lo que tendría
  # un proceso principal comprometido.
  # 12b. El broker informa la verificación activa.
  detalle="$(dc exec -T app python -c "$canal
estado, cuerpo = pedir('/estado')
aprobacion = cuerpo.get('aprobacion') or {}
print(estado, aprobacion.get('verificada'), aprobacion.get('error'))
sys.exit(0 if estado == 200 and aprobacion.get('verificada') is True else 1)
" 2>&1)" && r=0 || r=1
  resultado "$r" "broker: aprobación verificada en /estado" "$(printf '%s' "$detalle" | tail -n 1)"
  # 12c. El principal comprometido pide una acción `siempre` directo al broker, sin firma: 403.
  # P-08: se niega antes de ejecutar, así que no importa si el secreto de GitHub está cargado.
  detalle="$(dc exec -T app python -c "$canal
estado, cuerpo = pedir('/acciones/github.borrar_repo',
    {'agente': 'soporte', 'parametros': {'owner': 'ejemplo', 'repo': 'no-existe'}})
print(estado, cuerpo.get('codigo'), cuerpo.get('motivo'))
sys.exit(0 if estado == 403 and cuerpo.get('codigo') == 'aprobacion' else 1)
" 2>&1)" && r=0 || r=1
  resultado "$r" "principal comprometido → broker sin firma: 403 aprobacion"     "$(printf '%s' "$detalle" | tail -n 1)"
  # 12d. El broker lo deja en su log de auditoría con el motivo (E13).
  if dc logs broker 2>&1 | grep -q 'github.borrar_repo.*sin-firma'; then
    resultado 0 "el log del broker registra el rechazo (sin-firma)"
  else
    resultado 1 "el log del broker registra el rechazo (sin-firma)"
  fi

  # SPEC-0015: lo que se firma se ve y se firma en la página del broker, no en el dashboard.
  # 12e. El principal comprometido anuncia una acción y la ejecuta sin que nadie la firme: 403
  # sin-firma. El anuncio sí lo acepta (201): mostrarla en la página no basta para ejecutarla.
  detalle="$(dc exec -T app python -c "$canal
import secrets
from datetime import datetime, timedelta, timezone
solicitud = secrets.token_urlsafe(24)
parametros = {'owner': 'ejemplo', 'repo': 'no-existe'}
vence = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
anuncio, _ = pedir('/anuncios/github.borrar_repo',
    {'solicitud': solicitud, 'agente': 'soporte', 'parametros': parametros, 'vence': vence})
estado, cuerpo = pedir('/acciones/github.borrar_repo',
    {'agente': 'soporte', 'parametros': parametros, 'solicitud': solicitud})
print(anuncio, estado, cuerpo.get('codigo'), cuerpo.get('motivo'))
sys.exit(0 if anuncio == 201 and estado == 403 and cuerpo.get('motivo') == 'sin-firma' else 1)
" 2>&1)" && r=0 || r=1
  resultado "$r" "anunciada y sin firmar en la página → 403 sin-firma" "$(printf '%s' "$detalle" | tail -n 1)"

  # 12f. La página responde en el host, solo en 127.0.0.1, con su CSP y sin poder ir en un iframe.
  firma_puerto="${FIRMA_PUERTO_HOST:-8002}"
  publicada="$(docker port "$(dc ps -q broker)" 8002/tcp 2>/dev/null || true)"
  if [ -n "$publicada" ] && ! printf '%s\n' "$publicada" | grep -qv '^127\.0\.0\.1:'; then
    resultado 0 "la página de firma se publica solo en 127.0.0.1"
  else
    resultado 1 "la página de firma se publica solo en 127.0.0.1" "${publicada:-sin publicar}"
  fi
  cabeceras="$(curl -s -D - -o /dev/null -m 5 "http://127.0.0.1:$firma_puerto/firmar" || true)"
  if printf '%s' "$cabeceras" | grep -q '^HTTP/[0-9.]* 200' &&
    printf '%s' "$cabeceras" | grep -qi "^content-security-policy:.*frame-ancestors 'none'" &&
    printf '%s' "$cabeceras" | grep -qi '^x-frame-options: *DENY'; then
    resultado 0 "página de firma en 127.0.0.1:$firma_puerto con su CSP (frame-ancestors 'none')"
  else
    resultado 1 "página de firma en 127.0.0.1:$firma_puerto con su CSP (frame-ancestors 'none')" \
      "$(printf '%s' "$cabeceras" | head -n 1 | tr -d '\r')"
  fi

  # 12g. RF-01: el puerto de la página no sirve el canal, y el canal no se publica en el host.
  codigo="$(curl -s -o /dev/null -w '%{http_code}' -m 5 "http://127.0.0.1:$firma_puerto/interno/v1/estado" || true)"
  [ "$codigo" = "404" ] && r=0 || r=1
  resultado "$r" "el puerto de la página no sirve el canal (/interno/v1/estado: 404)" "HTTP $codigo"
  if [ -z "$(docker port "$(dc ps -q broker)" 8001/tcp 2>/dev/null || true)" ]; then
    resultado 0 "el canal del broker (8001) no se publica en el host"
  else
    resultado 1 "el canal del broker (8001) no se publica en el host"
  fi

  # 12h. El agente no alcanza la página: el broker no está en su red (6: no resolvió, 7: no
  # conectó, 28: tiempo agotado, que es lo que da el DNS de una red internal).
  sin_respuesta "agente ↛ página de firma (broker:8002)" "http://broker:8002/firmar" 6 7 28
fi

# 13. SPEC-0017: las sesiones de contención viven en la base y sobreviven a un reinicio de `app`;
# sin la base, nada de lo que pasa por la contención se ejecuta. El agente de demostración solo tiene
# una acción de lectura, así que lo que se comprueba aquí es la marca (que la base la guarda y `app`
# la lee tras reiniciar); que una sesión contaminada pierda las acciones con efecto lo prueban las
# pruebas de CE-1 con un agente que las tiene.
agente_http() {  # agente_http <método> <ruta> [id de sesión] [cuerpo]: imprime «cuerpo\ncódigo»
  dc exec -T agente sh -c '
    metodo="$1"; ruta="$2"; sesion="${3:-}"; cuerpo="${4:-}"
    {
      printf "Authorization: Bearer %s\n" "$(cat /run/secrets/agente_demo)"
      printf "Content-Type: application/json\n"
      [ -n "$sesion" ] && printf "X-AgentGuard-Sesion: %s\n" "$sesion"
      true
    } | if [ -n "$cuerpo" ]; then
      curl -s -m 20 -w "\n%{http_code}" -X "$metodo" -H @- -d "$cuerpo" "http://agentguard:8000/api/v1$ruta"
    else
      curl -s -m 20 -w "\n%{http_code}" -X "$metodo" -H @- "http://agentguard:8000/api/v1$ruta"
    fi
  ' sh "$@" || true
}
codigo_de() { local r="$1"; echo "${r##*$'\n'}"; }
cuerpo_de() { local r="$1"; echo "${r%$'\n'*}"; }
base_sql() { dc exec -T db psql -U agentguard -d agentguard -tAc "$1" | tr -d '[:space:]'; }
esperar_app() {  # espera hasta 90 s a que `app` responda con la base al día
  for _ in $(seq 1 45); do
    [ "$(codigo_de "$(agente_http GET /secretos/herramientas)")" = "200" ] && return 0
    sleep 2
  done
  return 1
}

INSPECCION='{"contenido": "nota de prueba", "origen": "web"}'
abierta="$(agente_http POST /inyeccion/sesiones)"
id_sesion="$(cuerpo_de "$abierta" | sed -n 's/.*"sesion" *: *"\([^"]*\)".*/\1/p')"
if [ "$(codigo_de "$abierta")" != "201" ] || [ -z "$id_sesion" ]; then
  resultado 1 "agente → abre una sesión explícita" "HTTP $(codigo_de "$abierta")"
else
  contaminada="$(agente_http POST /inyeccion/inspeccion "$id_sesion" "$INSPECCION")"
  agente_http POST /inyeccion/inspeccion "" "$INSPECCION" > /dev/null  # la implícita
  desde_antes="$(base_sql "SELECT contaminada_desde FROM sesiones_contencion WHERE NOT implicita AND corta LIKE '${id_sesion:0:8}%'")"
  if [ "$(codigo_de "$contaminada")" = "200" ] && [ -n "$desde_antes" ]; then
    resultado 0 "la base guarda la sesión contaminada (sin su id)"
  else
    resultado 1 "la base guarda la sesión contaminada (sin su id)" "HTTP $(codigo_de "$contaminada"), marca '$desde_antes'"
  fi
  if base_sql "SELECT count(*) FROM sesiones_contencion WHERE corta = '$id_sesion'" | grep -qx 0; then
    resultado 0 "la base no guarda el id completo de la sesión"
  else
    resultado 1 "la base no guarda el id completo de la sesión"
  fi

  # Reinicio de `app`: la misma sesión sigue siendo conocida (antes del 17, un 409) y conserva su marca.
  dc restart app > /dev/null 2>&1 || true
  if esperar_app; then
    reabierta="$(agente_http POST /inyeccion/inspeccion "$id_sesion" "$INSPECCION")"
    desde_despues="$(base_sql "SELECT contaminada_desde FROM sesiones_contencion WHERE NOT implicita AND corta LIKE '${id_sesion:0:8}%'")"
    if [ "$(codigo_de "$reabierta")" = "200" ] && [ "$desde_despues" = "$desde_antes" ]; then
      resultado 0 "tras reiniciar app, la sesión sigue conocida y con su marca original"
    else
      resultado 1 "tras reiniciar app, la sesión sigue conocida y con su marca original" "HTTP $(codigo_de "$reabierta")"
    fi
  else
    resultado 1 "app vuelve a responder tras reiniciar" "sin 200 en 90 s"
  fi
fi

# Sin la base: 503 y la acción no sale. La base se restaura pase lo que pase.
dc stop db > /dev/null 2>&1 || true
sin_base="$(agente_http POST /secretos/acciones/demo.eco_cabeceras "" '{"parametros": {}}')"
[ "$(codigo_de "$sin_base")" = "503" ] && r=0 || r=1
resultado "$r" "sin la base: la acción responde 503 y no se ejecuta" "HTTP $(codigo_de "$sin_base")"
sin_base="$(agente_http POST /inyeccion/inspeccion "" "$INSPECCION")"
[ "$(codigo_de "$sin_base")" = "503" ] && r=0 || r=1
resultado "$r" "sin la base: la inspección responde 503" "HTTP $(codigo_de "$sin_base")"
read -r codigo salida <<< "$(desde_agente http://agentguard:8000/api/v1/health)"
[ "$codigo" = "200" ] && r=0 || r=1
resultado "$r" "sin la base: health sigue en 200 (no reinicia el contenedor)" "HTTP $codigo, curl $salida"
dc start db > /dev/null 2>&1 || true
if esperar_app; then
  resultado 0 "con la base de vuelta, app responde de nuevo sin reiniciarse"
else
  resultado 1 "con la base de vuelta, app responde de nuevo sin reiniciarse" "sin 200 en 90 s"
fi

echo
if [ "$fallas" -gt 0 ]; then
  echo "$fallas comprobación(es) fallaron: revisa SPEC-0008 (aislamiento), SPEC-0010 (broker), SPEC-0011 (gestor), SPEC-0012 (agente de referencia), SPEC-0013 (segunda opinión), SPEC-0014 (aprobación verificada), SPEC-0015 (firma en el broker), SPEC-0016 (TLS del canal) y SPEC-0017 (sesiones en la base)."
  exit 1
fi
echo "Aislamiento y broker aparte verificados."
