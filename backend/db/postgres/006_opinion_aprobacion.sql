-- SPEC-0022: la opinión del modelo sobre la acción pendiente: si se pidió y qué marcas llegaron
-- (NULL: ninguna respuesta). Códigos cerrados, nunca texto del modelo ni parámetros.
ALTER TABLE aprobaciones
    ADD COLUMN opinion_pedida boolean NOT NULL DEFAULT false,
    ADD COLUMN opinion_marcas text[]
        CHECK (opinion_marcas <@ ARRAY['datos_sensibles', 'destructiva', 'dirige']::text[]);
