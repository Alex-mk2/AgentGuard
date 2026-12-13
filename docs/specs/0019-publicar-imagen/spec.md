# SPEC-0019 — Publicar la imagen en GHCR

> Estado: **aprobada** (decisiones D-01 y D-02) · Autor: Alex · Fecha: 2026-12-13
> Hoja de ruta, «CD». Cubre la mitad de **entrega** (publicar); el despliegue queda fuera.

## Objetivo
Que cada cambio integrado en `main` deje una imagen de AgentGuard en
`ghcr.io/alex-mk2/agentguard`, comprobada y con prueba de su origen, que se pueda correr sin
construirla.

Hoy la imagen se construye en la capa `imagen` de cada PR y se descarta.

## Historias de usuario

### H1 (P1) — Publicar al integrar
Como responsable del proyecto, quiero que integrar un PR publique la imagen sola, para no
construirla ni subirla a mano.

- **E1.** Un commit nuevo en `main` publica la imagen con dos etiquetas: `sha-<commit>`, que señala
  ese commit, y `main`, que señala la publicada más reciente.
- **E2.** Lo publicado es exactamente lo que pasó las comprobaciones: no se reconstruye entre medio.
- **E3.** Antes de publicar, la imagen pasa Trivy con el criterio de la capa `imagen` (falla con
  HIGH o CRITICAL que tengan arreglo) y arranca sin base respondiendo `/api/v1/health`. Si algo
  falla, no se publica nada.
- **E4.** Un PR nunca publica ni recibe permiso de escritura en el registro.

### H2 (P1) — Saber de dónde salió
Como quien va a correr la imagen, quiero comprobar que la construyó este repo desde un commit
concreto, para no confiar solo en el nombre.

- **E5.** Cada imagen publicada lleva una atestación de procedencia (repo, commit y flujo), que se
  comprueba con `gh attestation verify`.
- **E6.** La imagen declara su repositorio y su commit en las etiquetas OCI
  (`org.opencontainers.image.source` y `.revision`).

### H3 (P2) — Correrla sin construir
- **E7.** El README explica cómo levantar el `docker compose` con la imagen publicada y cómo
  verificarla antes.
- **E8.** Si no se pide la imagen publicada, `docker compose up --build` sigue como hoy.

## Requisitos funcionales
- **RF-01.** Solo el trabajo que publica tiene permisos de escritura (paquetes y atestaciones).
- **RF-02.** No se crean secretos ni tokens personales: basta el `GITHUB_TOKEN` de la corrida.
- **RF-03.** Las acciones van fijadas por SHA, como en el resto del CI.
- **RF-04.** Una etiqueta `sha-<commit>` publicada no cambia de contenido. `main` solo avanza: una
  corrida atrasada o repetida no la devuelve a un commit anterior.
- **RF-05.** `main` se mueve solo a una imagen que ya tiene su atestación.
- **RF-06.** Solo `linux/amd64`.

## Casos borde
- Trivy encuentra una vulnerabilidad publicada después de que el PR pasó: no se publica, la corrida
  queda en rojo y `main` sigue en la imagen anterior.
- El registro falla a medias, o falla la atestación: la corrida queda en rojo y repetirla completa
  lo que falta.
- Dos integraciones seguidas: `main` termina en la más reciente. La intermedia puede quedar sin
  imagen.
- Un PR que solo cambia documentación también publica: no se filtra por archivos.
- La primera publicación deja el paquete privado: hacerlo público es un paso manual, una vez.
  (En la práctica quedó público sin ese paso; ver [T9](tasks.md#resultado-de-t9-commit-cf637a1-digest-sha2565cbc2e1f).)

## Criterios de éxito
- Tras integrar un PR, la imagen está publicada con sus dos etiquetas en menos de 10 minutos.
- `gh attestation verify` acepta la imagen publicada y rechaza una construida en local.
- En un equipo sin sesión iniciada en el registro, `docker pull` funciona y el stack arranca con esa
  imagen.
- Las 5 capas siguen en verde y la protección de `main` no cambia.

## Supuestos
- GHCR no tiene costo para paquetes públicos (no verificado al escribir esta spec).
- `main` sigue exigiendo PR y la rama al día, así que lo que se publica ya pasó las 5 capas.

## Fuera de alcance
- Desplegar la imagen en un servidor.
- Publicar la imagen del agente de referencia.
- Versiones numeradas y releases (ver P-B).
- `arm64`, SBOM, reconstrucción programada y limpieza de imágenes viejas.

## Decisiones (antes preguntas abiertas P-A y P-B; aprobadas por Alex el 2026-12-13)
- **D-01 — El paquete es público.** El código ya es público y la capa `imagen` comprueba que no
  lleve `.env` ni archivos privados. **No se puede deshacer.** Se descartó dejarlo privado: exige
  un token para descargarlo.
- **D-02 — Sin versiones numeradas (`v0.2.0`) por ahora.** Con `sha-<commit>` y `main` alcanza
  mientras no haya quien dependa de una versión.
