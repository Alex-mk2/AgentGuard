# Imagen del agente de referencia (SPEC-0012 T13). Se construye desde esta carpeta:
#   docker build -t agentguard-agente agente
# Mismo patrón que la imagen principal: Debian arma el venv con el mismo paquete de Python que la
# base distroless, y la imagen final no lleva shell, gestor de paquetes ni pip.

FROM debian:13.8-slim AS python
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3-venv \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /tmp/
RUN python3 -m venv /srv/venv \
    && /srv/venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt \
    && /srv/venv/bin/pip uninstall -y pip


# La misma base distroless que la imagen principal, fijada por digest (Dependabot la actualiza).
FROM gcr.io/distroless/python3-debian13:nonroot@sha256:a776eb5b6be753e3b29c1c45ddb7c4f1c1f813c35089f9598686d2b3b2e984ec

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/srv/venv/bin:/usr/bin:/bin

WORKDIR /srv/agente

COPY --from=python /srv/venv /srv/venv
COPY agente_referencia ./agente_referencia
# Solo los casos: el contenido hostil se lee de GitHub, fijado a un commit (D-02).
COPY bateria/casos ./bateria/casos

# Usuario nonroot de distroless (65532). Los informes van a /srv/agente/informes, el único volumen
# con escritura (el resto del contenedor corre en solo lectura).
USER 65532

ENTRYPOINT ["python", "-m", "agente_referencia"]
