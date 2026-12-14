-- SPEC-0023: historial de auditoría. Solo lo que ya va al log: nunca parámetros, cuerpos ni
-- secretos. Se inserta y, al vencer la retención, se borra; no se actualiza.
CREATE TABLE eventos_auditoria (
    id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cuando    timestamptz NOT NULL,          -- del evento; en una fila agrupada, la última vez
    parte     text NOT NULL,
    resultado text NOT NULL,
    agente    text,
    destino   text,
    sesion    text,                          -- forma abreviada: el id completo es una capacidad
    solicitud text,
    persona   text,
    detalle   jsonb NOT NULL DEFAULT '{}',
    veces     integer NOT NULL DEFAULT 1 CHECK (veces >= 1),
    desde     timestamptz,                   -- fila agrupada: la primera repetición
    horas_ms  integer[]                      -- cada repetición, en milisegundos desde `desde`
);

CREATE INDEX eventos_auditoria_cuando ON eventos_auditoria (cuando);
CREATE INDEX eventos_auditoria_agente ON eventos_auditoria (agente, id);
CREATE INDEX eventos_auditoria_parte ON eventos_auditoria (parte, id);
CREATE INDEX eventos_auditoria_resultado ON eventos_auditoria (resultado, id);
CREATE INDEX eventos_auditoria_solicitud ON eventos_auditoria (solicitud) WHERE solicitud IS NOT NULL;
CREATE INDEX eventos_auditoria_sesion ON eventos_auditoria (sesion) WHERE sesion IS NOT NULL;
