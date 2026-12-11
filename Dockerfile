# Imagen única del monolito (SPEC-0001 H6). Se construye desde la raíz del repo:
#   docker build -t agentguard .
# Etapa 1: Node construye el frontend. Etapa 2: Debian arma el entorno de Python. Etapa 3: una base
# distroless sirve la API y ese build. La imagen final no lleva shell, gestor de paquetes, Node,
# node_modules, pruebas ni .env (lista de permitidos en .dockerignore).

FROM node:24.23.0-slim AS frontend
WORKDIR /srv/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY frontend/ ./
RUN npm run build


# Mismo Debian y mismo paquete python3.13 que la base distroless: el venv apunta a /usr/bin/python3
# y las extensiones compiladas quedan con la ABI exacta del intérprete final.
FROM debian:13.8-slim AS python
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3-venv \
    && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt /tmp/
RUN python3 -m venv /srv/venv \
    && /srv/venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt \
    && /srv/venv/bin/pip uninstall -y pip


# Distroless (Debian 13, Python 3.13): sin shell ni apt. Fijada por digest; Dependabot la actualiza.
# Sus paquetes están registrados, así que Trivy los ve (la capa `imagen`).
FROM gcr.io/distroless/python3-debian13:nonroot@sha256:ea9e345788506e3b546f48ac256f461ab4c98bd08360878ae27fb1ec500304f0

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/srv/venv/bin:/usr/bin:/bin

WORKDIR /srv/backend

COPY --from=python /srv/venv /srv/venv

# Misma estructura que el repo: config.py busca frontend/dist relativo al código.
COPY backend/pyproject.toml ./
COPY backend/app ./app
# Migraciones NNN_nombre.sql: la app las aplica al arrancar o antes de la primera consulta (SPEC-0006).
COPY backend/db ./db
COPY --from=frontend /srv/frontend/dist /srv/frontend/dist
# SPEC-0015 P-10: la página de firma. La sirve solo el broker (`python -m app.broker`, en
# FIRMA_PUERTO); el proceso principal sigue sirviendo solo `dist`.
COPY --from=frontend /srv/frontend/dist-firma /srv/frontend/dist-firma

# Usuario nonroot de distroless (65532), sin shell de login.
USER 65532

# 8000: el proceso principal. 8002: la página de firma del broker (SPEC-0015 RF-01). El canal del
# broker (8001) no se expone: solo lo alcanza `app` por la red interna.
EXPOSE 8000 8002

# /health no consulta la base: una base caída no debe reiniciar el contenedor (SPEC-0001 D-01).
# Forma exec, sin shell (SPEC-0003 E17): Python lee PORT por su cuenta. Con TLS mutuo en el canal
# del broker (SPEC-0016 P-05) pregunta a su puerto de salud, que solo escucha en 127.0.0.1.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; e = os.environ; p = (e.get('SALUD_PUERTO') or '8003') if e.get('BROKER_TLS_CERT') else e.get('PORT', '8000'); urllib.request.urlopen('http://127.0.0.1:' + p + '/api/v1/health', timeout=4)"]

# app.arranque endurece el proceso (sin core dumps, no dumpable) y lanza uvicorn sin su log de
# acceso, que registra la IP (RF-08). Correr con --read-only --tmpfs /tmp --cap-drop ALL
# --security-opt no-new-privileges, como en docker-compose.yml y en la capa `imagen` del CI.
# La base trae ENTRYPOINT python3.13; se vacía para que el comando sea solo este.
ENTRYPOINT []
CMD ["python", "-m", "app.arranque"]
