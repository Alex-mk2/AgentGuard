-- SPEC-0015: la firma de quien aprueba vive en el broker, no en el proceso principal.
-- La firma se hace en la página del broker y el broker la guarda en su memoria (D-02): la columna
-- `firma` de SPEC-0014 ya no se usa. `requiere_firma` se queda: dice qué solicitudes ofrecen el
-- enlace a la página del broker.
ALTER TABLE aprobaciones DROP COLUMN firma;

-- Las passkeys se registran en la página del broker, que calcula el bloque para
-- APROBADORES_CONFIG (P-09): el dashboard ya no las guarda (E10).
DROP TABLE passkeys;
