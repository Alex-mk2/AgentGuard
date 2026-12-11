-- SPEC-0017: sesiones de contención (implícitas, explícitas y MCP) en Postgres.
-- Una sesión contaminada sigue contaminada tras un reinicio. Nunca se guarda el id de la sesión
-- (es una capacidad del runtime) ni contenido del agente.
CREATE TABLE sesiones_contencion (
    clave              bytea PRIMARY KEY,        -- SHA-256 del id de la sesión
    huella             bytea NOT NULL,           -- la que ata los boletos de aprobación (SPEC-0006)
    agente             text NOT NULL,
    implicita          boolean NOT NULL,
    corta              text NOT NULL,            -- forma abreviada para mostrar y auditar
    acciones           text[],                   -- NULL: todas las del agente (SPEC-0005 E10)
    hosts              text[],                   -- NULL: todos los del agente (SPEC-0005 E11)
    origen             text,                     -- origen de la primera contaminación
    contaminada_desde  timestamptz,              -- NULL: la sesión está limpia
    senales            jsonb NOT NULL DEFAULT '{}',  -- regla → conteo; nunca contenido
    version_mcp        text,                     -- NULL: no es una sesión MCP
    creada             timestamptz NOT NULL,
    ultima             timestamptz NOT NULL,     -- último uso: con él vence por inactividad
    CONSTRAINT contaminacion_completa CHECK ((origen IS NULL) = (contaminada_desde IS NULL))
);

CREATE INDEX sesiones_contencion_ultima ON sesiones_contencion (ultima);
CREATE INDEX sesiones_contencion_agente ON sesiones_contencion (agente) WHERE NOT implicita;
