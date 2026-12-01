-- SPEC-0009: cuentas de personas para el dashboard y sus sesiones.
-- Solo hashes: scrypt para las claves y SHA-256 para los ids de sesión (E2, E14).
CREATE TABLE personas (
    usuario    text PRIMARY KEY CHECK (usuario ~ '^[a-z][a-z0-9._-]{2,31}$' AND usuario <> 'admin'),
    nombre     text NOT NULL CHECK (char_length(nombre) BETWEEN 1 AND 80),
    rol        text NOT NULL CHECK (rol IN ('lector', 'aprobador')),
    clave      text NOT NULL,                  -- "scrypt$<log2 n>$<r>$<p>$<sal>$<hash>"
    activa     boolean NOT NULL DEFAULT true,
    creada     timestamptz NOT NULL,
    cambiada   timestamptz NOT NULL            -- último cambio de clave, rol o estado
);

CREATE TABLE sesiones_personas (
    id         bytea PRIMARY KEY,              -- SHA-256 del valor de la cookie
    usuario    text NOT NULL REFERENCES personas (usuario) ON DELETE CASCADE,
    creada     timestamptz NOT NULL,
    usada      timestamptz NOT NULL
);

CREATE INDEX sesiones_personas_por_usuario ON sesiones_personas (usuario);
