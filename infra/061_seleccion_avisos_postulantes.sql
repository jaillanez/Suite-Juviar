-- DMZ: avisos de Selección por WhatsApp a los postulantes y sus respuestas.
--
--   * Gestión deja cada aviso en la cola de mensajes del bot (fila.aviso_personal, tipo 'seleccion')
--     con fila.seleccion_encolar: postulación recibida, citación a entrevista (botones «Confirmo» /
--     «Necesito otro horario»), recordatorio del día anterior, no seleccionado, y el enlace de
--     evaluación al entrevistador. Lleva la plantilla de Meta y sus parámetros; si Meta todavía no
--     la aprobó, el bot manda el texto (llega si la persona escribió en las últimas 24 h).
--   * El postulante contesta «Confirmo» o «Necesito otro horario» (botón o escrito): el bot lo
--     anota con fila.seleccion_responder. Si escribe BAJA, fila.seleccion_dar_baja: no le sale
--     nada más de Selección y lo pendiente se cancela.
--   * Gestión lee las respuestas (y las bajas) con fila.seleccion_respuestas_pendientes y las da
--     por leídas con fila.seleccion_confirmar_respuestas; ve si cada aviso salió con
--     fila.seleccion_envios.
--
-- Gestión y el bot no escriben las tablas: usan estas funciones, que validan y ponen topes. Se
-- aplica en la DMZ con el rol administrador ANTES de instalar Gestión y el bot nuevos (los
-- anteriores siguen andando con esto aplicado). Transaccional e idempotente.

BEGIN;

-- --- Bajas y respuestas ------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS fila.seleccion_baja (
    telefono text PRIMARY KEY CHECK (telefono ~ '^[0-9]{8,20}$'),
    creado_en timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS fila.seleccion_respuesta (
    id bigserial PRIMARY KEY,
    ref text CHECK (ref IS NULL OR ref ~ '^[0-9a-f]{32}$'),  -- la entrevista en Gestión
    telefono text NOT NULL CHECK (telefono ~ '^[0-9]{8,20}$'),
    respuesta text NOT NULL CHECK (respuesta IN ('confirma', 'otro_horario', 'baja')),
    recibido_en timestamptz NOT NULL DEFAULT now(),
    tomado_en timestamptz,
    confirmado_en timestamptz,
    CHECK ((respuesta = 'baja') = (ref IS NULL))
);
CREATE INDEX IF NOT EXISTS ix_seleccion_respuesta_pendiente ON fila.seleccion_respuesta (id) WHERE confirmado_en IS NULL;

-- --- Cola de mensajes: tipo 'seleccion' ---------------------------------------------------

ALTER TABLE fila.aviso_personal ADD COLUMN IF NOT EXISTS seleccion_ref text
    CHECK (seleccion_ref IS NULL OR seleccion_ref ~ '^[0-9a-f]{32}$');
CREATE INDEX IF NOT EXISTS ix_aviso_personal_seleccion ON fila.aviso_personal (telefono, id DESC)
    WHERE tipo = 'seleccion';

DO $$
DECLARE v_nombre text;
BEGIN
    FOR v_nombre IN
        SELECT c.conname FROM pg_constraint c
         WHERE c.conrelid = 'fila.aviso_personal'::regclass AND c.contype = 'c'
           AND c.conname IN ('aviso_personal_tipo_valido', 'aviso_personal_datos_por_tipo')
    LOOP
        EXECUTE format('ALTER TABLE fila.aviso_personal DROP CONSTRAINT %I', v_nombre);
    END LOOP;
END $$;
ALTER TABLE fila.aviso_personal ADD CONSTRAINT aviso_personal_tipo_valido
    CHECK (tipo IN ('micro', 'certificado', 'mantenimiento', 'semanal', 'clave', 'ot', 'cartelera', 'seleccion'));
ALTER TABLE fila.aviso_personal ADD CONSTRAINT aviso_personal_datos_por_tipo CHECK (
    (tipo = 'micro' AND aviso_micro_id IS NOT NULL AND recorrido IS NOT NULL)
    OR (tipo = 'certificado' AND mensaje_rrhh_id IS NOT NULL AND texto IS NOT NULL)
    OR (tipo = 'mantenimiento' AND registro_id IS NOT NULL AND texto IS NOT NULL)
    OR (tipo = 'semanal' AND texto IS NOT NULL AND clave IS NOT NULL)
    OR (tipo = 'clave' AND texto IS NOT NULL AND plantilla IS NOT NULL)
    OR (tipo = 'ot' AND texto IS NOT NULL AND plantilla IS NOT NULL AND clave IS NOT NULL)
    OR (tipo = 'cartelera' AND cartelera_id IS NOT NULL AND texto IS NOT NULL AND plantilla IS NOT NULL
        AND parametros IS NOT NULL AND clave IS NOT NULL)
    OR (tipo = 'seleccion' AND seleccion_ref IS NOT NULL AND texto IS NOT NULL AND plantilla IS NOT NULL
        AND parametros IS NOT NULL AND clave IS NOT NULL));


-- === Gestión ===============================================================================

-- Deja un aviso para un postulante (o para quien lo entrevista). Idempotente por p_clave: volver a
-- llamarla con la misma clave devuelve el mismo número. Topes: 6 por celular por día y 500 por hora.
CREATE OR REPLACE FUNCTION fila.seleccion_encolar(
    p_ref text, p_telefono text, p_texto text, p_plantilla text, p_parametros jsonb, p_clave text
) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v_id bigint;
BEGIN
    IF p_ref IS NULL OR p_ref !~ '^[0-9a-f]{32}$' THEN
        RAISE EXCEPTION 'referencia inválida' USING ERRCODE = 'P0001';
    END IF;
    IF p_telefono IS NULL OR p_telefono !~ '^[0-9]{10,15}$' THEN
        RAISE EXCEPTION 'el celular no es válido' USING ERRCODE = 'P0001';
    END IF;
    IF p_plantilla IS NULL OR p_plantilla NOT IN (
            'seleccion_postulacion_recibida', 'seleccion_entrevista_citada', 'seleccion_entrevista_recordatorio',
            'seleccion_no_seleccionado', 'seleccion_evaluacion_entrevista') THEN
        RAISE EXCEPTION 'plantilla desconocida' USING ERRCODE = 'P0001';
    END IF;
    IF p_texto IS NULL OR length(btrim(p_texto)) NOT BETWEEN 1 AND 1500 THEN
        RAISE EXCEPTION 'falta el texto del mensaje' USING ERRCODE = 'P0001';
    END IF;
    IF p_clave IS NULL OR p_clave !~ '^seleccion:[A-Za-z0-9:_-]{1,110}$' THEN
        RAISE EXCEPTION 'clave inválida' USING ERRCODE = 'P0001';
    END IF;
    IF p_parametros IS NULL OR jsonb_typeof(p_parametros) <> 'array'
       OR jsonb_array_length(p_parametros) NOT BETWEEN 1 AND 6
       OR EXISTS (SELECT 1 FROM jsonb_array_elements(p_parametros) o
                   WHERE jsonb_typeof(o) <> 'string' OR length(o #>> '{}') NOT BETWEEN 1 AND 200) THEN
        RAISE EXCEPTION 'parámetros inválidos' USING ERRCODE = 'P0001';
    END IF;
    IF p_plantilla <> 'seleccion_evaluacion_entrevista'
       AND EXISTS (SELECT 1 FROM fila.seleccion_baja b WHERE b.telefono = p_telefono) THEN
        RAISE EXCEPTION 'pidió no recibir más mensajes (BAJA)' USING ERRCODE = 'P0001';
    END IF;
    SELECT id INTO v_id FROM fila.aviso_personal WHERE clave = p_clave;
    IF v_id IS NOT NULL THEN
        RETURN v_id;
    END IF;
    IF (SELECT count(*) FROM fila.aviso_personal
         WHERE tipo = 'seleccion' AND telefono = p_telefono AND creado_en > now() - interval '1 day') >= 6 THEN
        RAISE EXCEPTION 'tope de avisos por día para ese celular' USING ERRCODE = 'P0001';
    END IF;
    IF (SELECT count(*) FROM fila.aviso_personal
         WHERE tipo = 'seleccion' AND creado_en > now() - interval '1 hour') >= 500 THEN
        RAISE EXCEPTION 'tope de avisos de selección por hora' USING ERRCODE = 'P0001';
    END IF;
    INSERT INTO fila.aviso_personal (tipo, telefono, texto, plantilla, parametros, clave, seleccion_ref)
    VALUES ('seleccion', p_telefono, left(p_texto, 1500), p_plantilla, p_parametros, p_clave, p_ref)
    ON CONFLICT (clave) WHERE clave IS NOT NULL DO NOTHING
    RETURNING id INTO v_id;
    IF v_id IS NULL THEN
        SELECT id INTO v_id FROM fila.aviso_personal WHERE clave = p_clave;
    END IF;
    RETURN v_id;
END $$;

-- Cómo va cada aviso: si salió, y si falló (5 intentos o 23 horas sin salir).
CREATE OR REPLACE FUNCTION fila.seleccion_envios(p_ids bigint[])
RETURNS TABLE (id bigint, enviado_en timestamptz, fallo boolean, error text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    SELECT a.id, a.enviado_en,
           (a.enviado_en IS NULL AND (a.intentos >= 5 OR a.creado_en <= now() - interval '23 hours')),
           a.ultimo_error
      FROM fila.aviso_personal a
     WHERE a.tipo = 'seleccion' AND a.id = ANY(p_ids[1:500])
$$;

-- Respuestas y bajas que Gestión todavía no leyó (las toma; si no las confirma, vuelven a los 5 min).
CREATE OR REPLACE FUNCTION fila.seleccion_respuestas_pendientes(p_lote integer)
RETURNS TABLE (id bigint, ref text, telefono text, respuesta text, recibido_en timestamptz)
LANGUAGE sql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    UPDATE fila.seleccion_respuesta r SET tomado_en = now()
     WHERE r.id IN (SELECT x.id FROM fila.seleccion_respuesta x
                     WHERE x.confirmado_en IS NULL
                       AND (x.tomado_en IS NULL OR x.tomado_en < now() - interval '5 minutes')
                     ORDER BY x.id LIMIT LEAST(GREATEST(p_lote, 1), 500)
                     FOR UPDATE SKIP LOCKED)
    RETURNING r.id, r.ref, r.telefono, r.respuesta, r.recibido_en
$$;

-- Ya leídas por Gestión: no vuelven más.
CREATE OR REPLACE FUNCTION fila.seleccion_confirmar_respuestas(p_ids bigint[]) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    UPDATE fila.seleccion_respuesta SET confirmado_en = now() WHERE id = ANY(p_ids[1:500]) AND confirmado_en IS NULL
$$;


-- === Bot ===================================================================================

-- «Confirmo» (p_respuesta 'confirma') o «Necesito otro horario» ('otro_horario'). Con p_aviso (el
-- número del mensaje que traía el botón) responde a ese; sin él, a la última citación o recordatorio
-- que le salió a ese celular en los últimos 7 días. Devuelve 'registrado', o nada si no tenía qué
-- contestar. Tope: 20 respuestas por celular por día.
CREATE OR REPLACE FUNCTION fila.seleccion_responder(p_telefono text, p_aviso bigint, p_respuesta text)
RETURNS TABLE (estado text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v_ref text;
BEGIN
    IF p_respuesta IS NULL OR p_respuesta NOT IN ('confirma', 'otro_horario') THEN
        RETURN;
    END IF;
    SELECT a.seleccion_ref INTO v_ref FROM fila.aviso_personal a
     WHERE a.tipo = 'seleccion' AND a.telefono = p_telefono AND a.enviado_en IS NOT NULL
       AND a.plantilla IN ('seleccion_entrevista_citada', 'seleccion_entrevista_recordatorio')
       AND a.enviado_en > now() - interval '7 days'
       AND (p_aviso IS NULL OR a.id = p_aviso)
     ORDER BY a.id DESC LIMIT 1;
    IF v_ref IS NULL THEN
        RETURN;
    END IF;
    IF (SELECT count(*) FROM fila.seleccion_respuesta
         WHERE telefono = p_telefono AND recibido_en > now() - interval '1 day') >= 20 THEN
        RETURN;
    END IF;
    INSERT INTO fila.seleccion_respuesta (ref, telefono, respuesta) VALUES (v_ref, p_telefono, p_respuesta);
    RETURN QUERY SELECT 'registrado'::text;
END $$;

-- BAJA de un postulante: sólo cuenta si a ese celular le salió algún aviso de Selección en el último
-- año (si no, el mensaje sigue el camino de siempre). Cancela lo que tenga pendiente.
CREATE OR REPLACE FUNCTION fila.seleccion_dar_baja(p_telefono text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
BEGIN
    IF p_telefono IS NULL OR p_telefono !~ '^[0-9]{8,20}$' OR NOT EXISTS (
            SELECT 1 FROM fila.aviso_personal a
             WHERE a.tipo = 'seleccion' AND a.telefono = p_telefono AND a.creado_en > now() - interval '365 days'
               AND a.plantilla <> 'seleccion_evaluacion_entrevista') THEN
        RETURN false;
    END IF;
    INSERT INTO fila.seleccion_baja (telefono) VALUES (p_telefono) ON CONFLICT (telefono) DO NOTHING;
    IF FOUND THEN
        INSERT INTO fila.seleccion_respuesta (ref, telefono, respuesta) VALUES (NULL, p_telefono, 'baja');
    END IF;
    UPDATE fila.aviso_personal SET intentos = 5, ultimo_error = 'pidió la baja'
     WHERE tipo = 'seleccion' AND telefono = p_telefono AND enviado_en IS NULL
       AND plantilla <> 'seleccion_evaluacion_entrevista';
    RETURN true;
END $$;


-- === Permisos ==============================================================================

REVOKE ALL ON FUNCTION fila.seleccion_encolar(text, text, text, text, jsonb, text),
    fila.seleccion_envios(bigint[]),
    fila.seleccion_respuestas_pendientes(integer),
    fila.seleccion_confirmar_respuestas(bigint[]),
    fila.seleccion_responder(text, bigint, text),
    fila.seleccion_dar_baja(text)
    FROM PUBLIC;

GRANT EXECUTE ON FUNCTION fila.seleccion_encolar(text, text, text, text, jsonb, text),
    fila.seleccion_envios(bigint[]),
    fila.seleccion_respuestas_pendientes(integer),
    fila.seleccion_confirmar_respuestas(bigint[])
    TO gestion_tablero;

GRANT EXECUTE ON FUNCTION fila.seleccion_responder(text, bigint, text), fila.seleccion_dar_baja(text)
    TO consulta_bot;

COMMIT;
