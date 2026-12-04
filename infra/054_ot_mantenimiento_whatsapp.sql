-- DMZ: aviso por WhatsApp al jefe de Mantenimiento cuando entra una orden de trabajo interna (OT).
--
--   * Gestión encola el aviso en la cola de mensajes al personal (fila.aviso_personal, tipo 'ot') con
--     la plantilla orden_trabajo_nueva de Meta; el worker del bot lo toma y lo manda como los demás.
--   * Sólo a celulares activos marcados como personal de Mantenimiento («Personal en el bot»).
--   * Un aviso por OT y celular (clave), y un tope por hora para que nadie use la cola en masa.
--
-- Se aplica en la DMZ con el rol administrador ANTES de instalar el bot y Gestión nuevos (el bot y
-- Gestión anteriores siguen andando con esto aplicado). Transaccional e idempotente.
-- Si en Parámetros el aviso de las OT va por mail (lo que viene elegido), esta migración no se usa.

BEGIN;

-- --- Cola de mensajes al personal: tipo 'ot' -----------------------------------------------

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
    CHECK (tipo IN ('micro', 'certificado', 'mantenimiento', 'semanal', 'clave', 'ot'));
ALTER TABLE fila.aviso_personal ADD CONSTRAINT aviso_personal_datos_por_tipo CHECK (
    (tipo = 'micro' AND aviso_micro_id IS NOT NULL AND recorrido IS NOT NULL)
    OR (tipo = 'certificado' AND mensaje_rrhh_id IS NOT NULL AND texto IS NOT NULL)
    OR (tipo = 'mantenimiento' AND registro_id IS NOT NULL AND texto IS NOT NULL)
    OR (tipo = 'semanal' AND texto IS NOT NULL AND clave IS NOT NULL)
    OR (tipo = 'clave' AND texto IS NOT NULL AND plantilla IS NOT NULL)
    OR (tipo = 'ot' AND texto IS NOT NULL AND plantilla IS NOT NULL AND clave IS NOT NULL));

-- Encola el aviso de una OT nueva para un celular de Mantenimiento. Devuelve false si ese aviso ya
-- estaba en la cola (la misma OT al mismo celular).
CREATE OR REPLACE FUNCTION fila.encolar_aviso_ot_mantenimiento(
    p_telefono text, p_numero integer, p_texto text, p_parametros jsonb
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v_id bigint;
BEGIN
    IF p_numero IS NULL OR p_numero < 1 OR p_numero > 999999 THEN
        RAISE EXCEPTION 'número de orden inválido' USING ERRCODE = 'P0001';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM consulta.telefono_personal tp
                    WHERE tp.telefono = p_telefono AND tp.activo AND tp.mantenimiento) THEN
        RAISE EXCEPTION 'ese celular no está cargado como personal de Mantenimiento' USING ERRCODE = 'P0001';
    END IF;
    IF p_texto IS NULL OR btrim(p_texto) = '' THEN
        RAISE EXCEPTION 'falta el texto del aviso' USING ERRCODE = 'P0001';
    END IF;
    IF p_parametros IS NULL OR jsonb_typeof(p_parametros) <> 'array' OR jsonb_array_length(p_parametros) <> 4 THEN
        RAISE EXCEPTION 'parámetros inválidos' USING ERRCODE = 'P0001';
    END IF;
    IF (SELECT count(*) FROM fila.aviso_personal
         WHERE tipo = 'ot' AND creado_en > now() - interval '1 hour') >= 60 THEN
        RAISE EXCEPTION 'tope de avisos de órdenes de trabajo por hora' USING ERRCODE = 'P0001';
    END IF;
    INSERT INTO fila.aviso_personal (tipo, telefono, texto, plantilla, parametros, clave)
    VALUES ('ot', p_telefono, left(p_texto, 1500), 'orden_trabajo_nueva', p_parametros,
            'ot:' || p_numero || ':' || p_telefono)
    ON CONFLICT (clave) WHERE clave IS NOT NULL DO NOTHING
    RETURNING id INTO v_id;
    RETURN v_id IS NOT NULL;
END $$;

REVOKE ALL ON FUNCTION fila.encolar_aviso_ot_mantenimiento(text, integer, text, jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION fila.encolar_aviso_ot_mantenimiento(text, integer, text, jsonb) TO gestion_tablero;

COMMIT;
