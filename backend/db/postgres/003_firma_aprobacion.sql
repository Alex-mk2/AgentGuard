-- SPEC-0014: la firma de quien aprueba, que el broker verifica por su cuenta.
-- `firma` guarda la aserción WebAuthn (FirmaDecision en JSON) solo mientras la solicitud está
-- aprobada y sin usar: se borra al usarla, al vencer y al cancelar.
ALTER TABLE aprobaciones
    ADD COLUMN requiere_firma boolean NOT NULL DEFAULT false,
    ADD COLUMN firma          jsonb;

-- Passkeys de los aprobadores. La copia de la base solo sirve para ofrecerla al firmar y para
-- avisar antes de tiempo: la que cuenta está en APROBADORES_CONFIG del broker (D-01, P-04).
CREATE TABLE passkeys (
    id            text PRIMARY KEY CHECK (
                      char_length(id) BETWEEN 16 AND 1366 AND id ~ '^[A-Za-z0-9_-]+$'
                  ),
    usuario       text NOT NULL REFERENCES personas (usuario) ON DELETE CASCADE,
    nombre        text NOT NULL CHECK (char_length(nombre) BETWEEN 1 AND 40),
    algoritmo     integer NOT NULL CHECK (algoritmo IN (-7, -8, -257)),
    clave_publica bytea NOT NULL CHECK (octet_length(clave_publica) BETWEEN 32 AND 1024),
    creada        timestamptz NOT NULL
);

CREATE INDEX passkeys_por_usuario ON passkeys (usuario);
