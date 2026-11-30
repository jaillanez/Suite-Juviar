-- DMZ: el personal de Mantenimiento registra por WhatsApp lo que hizo y los lunes recibe lo que le toca.
--
--   * «Personal en el bot» marca quién es de Mantenimiento y de qué bodega (consulta.telefono_personal).
--   * Esas personas mandan texto, audio o foto con el trabajo hecho. El bot lo deja en
--     fila.registro_mantenimiento; Gestión lo toma, transcribe el audio, lee la etiqueta de la foto,
--     interpreta el texto y le devuelve al empleado un resumen con botones («Confirmar»,
--     «Corregir», «Cancelar») o una pregunta (qué equipo, qué tarea). Lo que el empleado contesta
--     vuelve a la misma tabla, enganchado al mensaje que lo originó. Gestión registra sólo lo
--     confirmado.
--   * Si el bot no sabe si el mensaje es un trabajo hecho, una falla o algo para RRHH, pregunta con
--     botones y guarda cuál era el mensaje (consulta.personal_pregunta).
--   * Los audios de WhatsApp entran a la cola (consulta.bot_entrada.media_tipo).
--   * La cola de mensajes al personal (fila.aviso_personal) suma los de Mantenimiento (con botones)
--     y el aviso de los lunes (con la plantilla mantenimiento_semanal de Meta).
--
-- Los audios se borran de la DMZ apenas Gestión confirma que los tomó: en Gestión queda sólo el texto.
-- Gestión y el bot no escriben las tablas: usan las funciones de abajo, que validan.
-- Se aplica en la DMZ con el rol administrador ANTES de instalar el bot y Gestión nuevos (el bot y
-- Gestión anteriores siguen andando con esto aplicado). Transaccional e idempotente.

BEGIN;

-- --- Quién es de Mantenimiento ----------------------------------------------------------

ALTER TABLE consulta.telefono_personal ADD COLUMN IF NOT EXISTS mantenimiento boolean NOT NULL DEFAULT false;
ALTER TABLE consulta.telefono_personal ADD COLUMN IF NOT EXISTS bodega text
    CHECK (bodega IS NULL OR bodega ~ '^[a-z0-9_-]{2,30}$');

-- Marca (o desmarca) a un empleado del bot como personal de Mantenimiento y su bodega (NULL: todas).
CREATE OR REPLACE FUNCTION consulta.marcar_mantenimiento_personal(
    p_telefono text, p_mantenimiento boolean, p_bodega text, p_actor text
) RETURNS consulta.telefono_personal
LANGUAGE plpgsql SECURITY DEFINER SET search_path = consulta, pg_temp AS $$
DECLARE
    v_antes consulta.telefono_personal;
    v consulta.telefono_personal;
    v_bodega text := NULLIF(btrim(COALESCE(p_bodega, '')), '');
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién hace el cambio' USING ERRCODE = 'P0001';
    END IF;
    IF v_bodega IS NOT NULL AND v_bodega !~ '^[a-z0-9_-]{2,30}$' THEN
        RAISE EXCEPTION 'bodega inválida' USING ERRCODE = 'P0001';
    END IF;
    SELECT * INTO v_antes FROM consulta.telefono_personal WHERE telefono = p_telefono AND activo FOR UPDATE;
    IF v_antes.telefono IS NULL THEN
        RAISE EXCEPTION 'ese celular no está activo' USING ERRCODE = 'P0001';
    END IF;
    IF NOT COALESCE(p_mantenimiento, false) THEN
        v_bodega := NULL;
    END IF;
    IF v_antes.mantenimiento = COALESCE(p_mantenimiento, false) AND v_antes.bodega IS NOT DISTINCT FROM v_bodega THEN
        RETURN v_antes;
    END IF;
    UPDATE consulta.telefono_personal
       SET mantenimiento = COALESCE(p_mantenimiento, false), bodega = v_bodega,
           actualizado_por = left(p_actor, 100), actualizado_en = now()
     WHERE telefono = p_telefono
    RETURNING * INTO v;
    INSERT INTO consulta.personal_evento (telefono, tipo, actor, antes, despues)
    VALUES (p_telefono, 'cambio', left(p_actor, 100), to_jsonb(v_antes), to_jsonb(v));
    RETURN v;
END $$;

-- --- Audios en la cola del bot --------------------------------------------------------------

DO $$
DECLARE v_nombre text;
BEGIN
    FOR v_nombre IN
        SELECT c.conname FROM pg_constraint c
         WHERE c.conrelid = 'consulta.bot_entrada'::regclass AND c.contype = 'c'
           AND pg_get_constraintdef(c.oid) LIKE '%media_tipo%'
    LOOP
        EXECUTE format('ALTER TABLE consulta.bot_entrada DROP CONSTRAINT %I', v_nombre);
    END LOOP;
END $$;
ALTER TABLE consulta.bot_entrada ADD CONSTRAINT bot_entrada_media_tipo_check CHECK (
    media_tipo IS NULL OR media_tipo IN ('application/pdf', 'image/jpeg', 'image/png', 'image/webp',
                                         'audio/ogg', 'audio/mpeg', 'audio/mp4', 'audio/aac', 'audio/amr'));

-- --- Pregunta del bot: «¿esto es un trabajo hecho, una falla o para RRHH?» ------------------

CREATE TABLE IF NOT EXISTS consulta.personal_pregunta (
    telefono text PRIMARY KEY CHECK (telefono ~ '^[0-9]{8,20}$'),
    entrada_id bigint NOT NULL REFERENCES consulta.bot_entrada(id),
    creado_en timestamptz NOT NULL DEFAULT now()
);

-- --- Mensajes de Mantenimiento (trabajo hecho) ----------------------------------------------

CREATE TABLE IF NOT EXISTS fila.registro_mantenimiento (
    id bigserial PRIMARY KEY,
    telefono text NOT NULL CHECK (telefono ~ '^[0-9]{8,20}$'),
    nombre text NOT NULL,
    bodega text,
    tipo text NOT NULL CHECK (tipo IN ('texto', 'audio', 'foto')),
    texto text NOT NULL DEFAULT '' CHECK (length(texto) <= 1000),
    archivo bytea CHECK (archivo IS NULL OR octet_length(archivo) BETWEEN 200 AND 5000000),
    archivo_tipo text CHECK (archivo_tipo IS NULL OR archivo_tipo IN (
        'audio/ogg', 'audio/mpeg', 'audio/mp4', 'audio/aac', 'audio/amr', 'image/jpeg', 'image/png', 'image/webp')),
    -- La respuesta del empleado a una pregunta de Gestión: el mensaje que la originó.
    responde_a bigint REFERENCES fila.registro_mantenimiento(id),
    recibido_en timestamptz NOT NULL DEFAULT now(),
    tomado_en timestamptz,
    -- Lo que se le preguntó al empleado y está esperando su respuesta (sólo en el primer mensaje).
    pregunta text CHECK (pregunta IS NULL OR pregunta IN ('confirmar', 'elegir', 'dato', 'correccion')),
    opciones jsonb CHECK (opciones IS NULL OR (jsonb_typeof(opciones) = 'array' AND jsonb_array_length(opciones) <= 10)),
    pregunta_vence timestamptz,
    CHECK ((archivo IS NULL) = (archivo_tipo IS NULL)),
    CHECK (archivo IS NOT NULL OR length(btrim(texto)) > 0 OR tomado_en IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS ix_registro_mantenimiento_pendiente ON fila.registro_mantenimiento (id)
    WHERE tomado_en IS NULL;
CREATE INDEX IF NOT EXISTS ix_registro_mantenimiento_pregunta ON fila.registro_mantenimiento (telefono, id DESC)
    WHERE pregunta IS NOT NULL;

-- --- Cola de mensajes al personal: Mantenimiento (con botones) y aviso de los lunes --------

ALTER TABLE fila.aviso_personal ADD COLUMN IF NOT EXISTS registro_id bigint REFERENCES fila.registro_mantenimiento(id);
ALTER TABLE fila.aviso_personal ADD COLUMN IF NOT EXISTS opciones jsonb
    CHECK (opciones IS NULL OR (jsonb_typeof(opciones) = 'array' AND jsonb_array_length(opciones) <= 10));
ALTER TABLE fila.aviso_personal ADD COLUMN IF NOT EXISTS plantilla text
    CHECK (plantilla IS NULL OR plantilla ~ '^[a-z0-9_]{1,60}$');
ALTER TABLE fila.aviso_personal ADD COLUMN IF NOT EXISTS parametros jsonb
    CHECK (parametros IS NULL OR jsonb_typeof(parametros) = 'array');
-- Clave para que Gestión no encole dos veces el mismo mensaje al volver a sincronizar.
ALTER TABLE fila.aviso_personal ADD COLUMN IF NOT EXISTS clave text
    CHECK (clave IS NULL OR length(clave) BETWEEN 1 AND 120);
CREATE UNIQUE INDEX IF NOT EXISTS ux_aviso_personal_clave ON fila.aviso_personal (clave) WHERE clave IS NOT NULL;

-- Los CHECK de infra/042 no tienen nombre propio: se buscan por su definición.
DO $$
DECLARE v_nombre text;
BEGIN
    FOR v_nombre IN
        SELECT c.conname FROM pg_constraint c
         WHERE c.conrelid = 'fila.aviso_personal'::regclass AND c.contype = 'c'
           AND pg_get_constraintdef(c.oid) LIKE '%''micro''%'
    LOOP
        EXECUTE format('ALTER TABLE fila.aviso_personal DROP CONSTRAINT %I', v_nombre);
    END LOOP;
END $$;
ALTER TABLE fila.aviso_personal ADD CONSTRAINT aviso_personal_tipo_valido
    CHECK (tipo IN ('micro', 'certificado', 'mantenimiento', 'semanal'));
ALTER TABLE fila.aviso_personal ADD CONSTRAINT aviso_personal_datos_por_tipo CHECK (
    (tipo = 'micro' AND aviso_micro_id IS NOT NULL AND recorrido IS NOT NULL)
    OR (tipo = 'certificado' AND mensaje_rrhh_id IS NOT NULL AND texto IS NOT NULL)
    OR (tipo = 'mantenimiento' AND registro_id IS NOT NULL AND texto IS NOT NULL)
    OR (tipo = 'semanal' AND texto IS NOT NULL AND clave IS NOT NULL));

-- El worker toma los mensajes al personal: ahora también trae los botones y la plantilla.
-- (Cambian las columnas que devuelve: hay que borrarla y crearla de nuevo.)
DROP FUNCTION IF EXISTS fila.tomar_avisos_personal(integer);
CREATE FUNCTION fila.tomar_avisos_personal(p_lote integer)
RETURNS TABLE (id bigint, telefono text, tipo text, recorrido text, texto text, opciones jsonb,
               plantilla text, parametros jsonb)
LANGUAGE sql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    UPDATE fila.aviso_personal a
       SET tomado_en = now(), intentos = a.intentos + 1
     WHERE a.id IN (
        SELECT x.id FROM fila.aviso_personal x
         WHERE x.enviado_en IS NULL AND x.intentos < 5
           AND (x.tomado_en IS NULL OR x.tomado_en < now() - interval '2 minutes')
           AND x.creado_en > now() - CASE x.tipo WHEN 'micro' THEN interval '30 minutes'
                                                 WHEN 'semanal' THEN interval '12 hours'
                                                 ELSE interval '23 hours' END
         ORDER BY x.creado_en LIMIT LEAST(GREATEST(p_lote, 1), 50)
         FOR UPDATE SKIP LOCKED)
    RETURNING a.id, a.telefono, a.tipo, a.recorrido, a.texto, a.opciones, a.plantilla, a.parametros;
$$;


-- === Bot ===================================================================================

CREATE OR REPLACE FUNCTION fila._tipo_registro_valido(p_tipo text, p_archivo_tipo text) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path = fila, pg_temp AS $$
    SELECT CASE p_tipo
        WHEN 'texto' THEN p_archivo_tipo IS NULL
        WHEN 'audio' THEN p_archivo_tipo IN ('audio/ogg', 'audio/mpeg', 'audio/mp4', 'audio/aac', 'audio/amr')
        WHEN 'foto' THEN p_archivo_tipo IN ('image/jpeg', 'image/png', 'image/webp')
        ELSE false END
$$;

-- Trabajo hecho (o respuesta a una pregunta de Gestión) de un celular activo de Mantenimiento.
-- Con p_responde_a, la pregunta de ese mensaje deja de esperar. Tope por celular y por hora.
CREATE OR REPLACE FUNCTION fila.recibir_registro_mantenimiento(
    p_telefono text, p_tipo text, p_texto text, p_archivo bytea, p_archivo_tipo text, p_responde_a bigint
) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v consulta.telefono_personal;
    v_origen fila.registro_mantenimiento;
    v_id bigint;
BEGIN
    SELECT * INTO v FROM consulta.telefono_personal tp WHERE tp.telefono = p_telefono AND tp.activo;
    IF NOT FOUND OR NOT v.mantenimiento THEN
        RAISE EXCEPTION 'ese celular no está cargado como personal de Mantenimiento' USING ERRCODE = 'P0001';
    END IF;
    IF NOT fila._tipo_registro_valido(p_tipo, CASE WHEN p_archivo IS NULL THEN NULL ELSE p_archivo_tipo END) THEN
        RAISE EXCEPTION 'tipo de archivo no admitido' USING ERRCODE = 'P0001';
    END IF;
    IF p_tipo <> 'texto' AND p_archivo IS NULL THEN
        RAISE EXCEPTION 'falta el archivo' USING ERRCODE = 'P0001';
    END IF;
    IF (SELECT count(*) FROM fila.registro_mantenimiento
         WHERE telefono = p_telefono AND recibido_en > now() - interval '1 hour') >= 40 THEN
        RAISE EXCEPTION 'tope de mensajes por hora' USING ERRCODE = 'P0001';
    END IF;
    IF p_responde_a IS NOT NULL THEN
        SELECT * INTO v_origen FROM fila.registro_mantenimiento WHERE id = p_responde_a FOR UPDATE;
        IF NOT FOUND OR v_origen.telefono <> p_telefono THEN
            RAISE EXCEPTION 'esa pregunta no es de este celular' USING ERRCODE = 'P0001';
        END IF;
        UPDATE fila.registro_mantenimiento SET pregunta = NULL, opciones = NULL, pregunta_vence = NULL
         WHERE id = p_responde_a;
    END IF;
    INSERT INTO fila.registro_mantenimiento (telefono, nombre, bodega, tipo, texto, archivo, archivo_tipo, responde_a)
    VALUES (p_telefono, v.nombre, v.bodega, p_tipo, left(COALESCE(p_texto, ''), 1000), p_archivo,
            CASE WHEN p_archivo IS NULL THEN NULL ELSE p_archivo_tipo END, p_responde_a)
    RETURNING id INTO v_id;
    RETURN v_id;
END $$;

-- La pregunta de Gestión que ese celular tiene abierta (la última), si hay.
CREATE OR REPLACE FUNCTION fila.pregunta_mantenimiento_abierta(p_telefono text)
RETURNS TABLE(id bigint, pregunta text, opciones jsonb)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    SELECT r.id, r.pregunta, r.opciones FROM fila.registro_mantenimiento r
     WHERE r.telefono = p_telefono AND r.pregunta IS NOT NULL AND r.pregunta_vence > now()
     ORDER BY r.id DESC LIMIT 1
$$;

-- El empleado tocó «Corregir»: la próxima respuesta es la corrección.
CREATE OR REPLACE FUNCTION fila.pedir_correccion_mantenimiento(p_id bigint, p_telefono text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
BEGIN
    UPDATE fila.registro_mantenimiento SET pregunta = 'correccion', opciones = NULL,
           pregunta_vence = now() + interval '12 hours'
     WHERE id = p_id AND telefono = p_telefono AND pregunta = 'confirmar' AND pregunta_vence > now();
    RETURN FOUND;
END $$;


-- === Gestión ===============================================================================

CREATE OR REPLACE FUNCTION fila.registros_mantenimiento_pendientes(p_limite integer)
RETURNS TABLE(id bigint, telefono text, nombre text, bodega text, tipo text, texto text, archivo bytea,
              archivo_tipo text, responde_a bigint, recibido_en timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    SELECT r.id, r.telefono, r.nombre, r.bodega, r.tipo, r.texto, r.archivo, r.archivo_tipo, r.responde_a,
           r.recibido_en
      FROM fila.registro_mantenimiento r
     WHERE r.tomado_en IS NULL
     ORDER BY r.id
     LIMIT LEAST(GREATEST(COALESCE(p_limite, 20), 1), 50)
$$;

-- Gestión ya los procesó: dejan de estar pendientes y el audio o la foto se borran de la DMZ.
CREATE OR REPLACE FUNCTION fila.confirmar_registros_mantenimiento(p_ids bigint[]) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    UPDATE fila.registro_mantenimiento SET tomado_en = now(), archivo = NULL, archivo_tipo = NULL
     WHERE id = ANY(p_ids) AND tomado_en IS NULL
$$;

-- Gestión le escribe al empleado sobre un mensaje: el resumen para confirmar, una pregunta o el
-- resultado. Con p_pregunta, el mensaje queda esperando la respuesta 12 horas; sin pregunta, deja
-- de esperar. La clave evita mandarlo dos veces si Gestión vuelve a sincronizar.
CREATE OR REPLACE FUNCTION fila.escribir_mantenimiento(
    p_id bigint, p_clave text, p_texto text, p_pregunta text, p_opciones jsonb
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v fila.registro_mantenimiento;
    v_aviso bigint;
BEGIN
    SELECT * INTO v FROM fila.registro_mantenimiento WHERE id = p_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'ese mensaje de Mantenimiento no existe' USING ERRCODE = 'P0001';
    END IF;
    IF p_clave IS NULL OR btrim(p_clave) = '' OR p_texto IS NULL OR btrim(p_texto) = '' THEN
        RAISE EXCEPTION 'falta el texto para el empleado' USING ERRCODE = 'P0001';
    END IF;
    IF p_pregunta IS NOT NULL AND p_pregunta NOT IN ('confirmar', 'elegir', 'dato') THEN
        RAISE EXCEPTION 'pregunta desconocida' USING ERRCODE = 'P0001';
    END IF;
    IF p_opciones IS NOT NULL AND (jsonb_typeof(p_opciones) <> 'array' OR jsonb_array_length(p_opciones) > 10
       OR EXISTS (SELECT 1 FROM jsonb_array_elements(p_opciones) o
                   WHERE jsonb_typeof(o) <> 'string' OR length(o #>> '{}') NOT BETWEEN 1 AND 120)) THEN
        RAISE EXCEPTION 'opciones inválidas' USING ERRCODE = 'P0001';
    END IF;
    INSERT INTO fila.aviso_personal (tipo, telefono, registro_id, texto, opciones, clave)
    VALUES ('mantenimiento', v.telefono, p_id, left(p_texto, 1500),
            CASE WHEN jsonb_array_length(COALESCE(p_opciones, '[]'::jsonb)) > 0 THEN p_opciones END, left(p_clave, 120))
    ON CONFLICT (clave) WHERE clave IS NOT NULL DO NOTHING
    RETURNING id INTO v_aviso;
    IF v_aviso IS NULL THEN
        RETURN false;  -- ya estaba encolado
    END IF;
    -- Si tenía otra pregunta abierta en otro mensaje, esa deja de esperar: las respuestas van a esta.
    IF p_pregunta IS NOT NULL THEN
        UPDATE fila.registro_mantenimiento SET pregunta = NULL, opciones = NULL, pregunta_vence = NULL
         WHERE telefono = v.telefono AND id <> p_id AND pregunta IS NOT NULL;
    END IF;
    UPDATE fila.registro_mantenimiento
       SET pregunta = p_pregunta,
           opciones = CASE WHEN p_pregunta IS NULL THEN NULL ELSE p_opciones END,
           pregunta_vence = CASE WHEN p_pregunta IS NULL THEN NULL ELSE now() + interval '12 hours' END
     WHERE id = p_id;
    RETURN true;
END $$;

-- Aviso de los lunes a una persona de Mantenimiento: uno por persona y por semana.
CREATE OR REPLACE FUNCTION fila.encolar_aviso_semanal_mantenimiento(
    p_telefono text, p_semana text, p_texto text, p_parametros jsonb
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v_id bigint;
BEGIN
    IF p_semana IS NULL OR p_semana !~ '^[0-9]{4}-W[0-9]{2}$' THEN
        RAISE EXCEPTION 'semana inválida' USING ERRCODE = 'P0001';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM consulta.telefono_personal tp
                    WHERE tp.telefono = p_telefono AND tp.activo AND tp.mantenimiento) THEN
        RAISE EXCEPTION 'ese celular no está cargado como personal de Mantenimiento' USING ERRCODE = 'P0001';
    END IF;
    IF p_texto IS NULL OR btrim(p_texto) = '' THEN
        RAISE EXCEPTION 'falta el texto del aviso' USING ERRCODE = 'P0001';
    END IF;
    IF p_parametros IS NOT NULL AND jsonb_typeof(p_parametros) <> 'array' THEN
        RAISE EXCEPTION 'parámetros inválidos' USING ERRCODE = 'P0001';
    END IF;
    INSERT INTO fila.aviso_personal (tipo, telefono, texto, plantilla, parametros, clave)
    VALUES ('semanal', p_telefono, left(p_texto, 1500), 'mantenimiento_semanal', p_parametros,
            'semanal:' || p_telefono || ':' || p_semana)
    ON CONFLICT (clave) WHERE clave IS NOT NULL DO NOTHING
    RETURNING id INTO v_id;
    RETURN v_id IS NOT NULL;
END $$;


-- === Permisos ==============================================================================

REVOKE ALL ON FUNCTION consulta.marcar_mantenimiento_personal(text, boolean, text, text),
    fila.tomar_avisos_personal(integer),
    fila._tipo_registro_valido(text, text),
    fila.recibir_registro_mantenimiento(text, text, text, bytea, text, bigint),
    fila.pregunta_mantenimiento_abierta(text),
    fila.pedir_correccion_mantenimiento(bigint, text),
    fila.registros_mantenimiento_pendientes(integer),
    fila.confirmar_registros_mantenimiento(bigint[]),
    fila.escribir_mantenimiento(bigint, text, text, text, jsonb),
    fila.encolar_aviso_semanal_mantenimiento(text, text, text, jsonb)
    FROM PUBLIC;

GRANT EXECUTE ON FUNCTION fila.tomar_avisos_personal(integer),
    fila.recibir_registro_mantenimiento(text, text, text, bytea, text, bigint),
    fila.pregunta_mantenimiento_abierta(text),
    fila.pedir_correccion_mantenimiento(bigint, text)
    TO consulta_bot;
GRANT SELECT (mantenimiento, bodega) ON consulta.telefono_personal TO consulta_bot;
GRANT SELECT, INSERT, UPDATE, DELETE ON consulta.personal_pregunta TO consulta_bot;

GRANT EXECUTE ON FUNCTION consulta.marcar_mantenimiento_personal(text, boolean, text, text),
    fila.registros_mantenimiento_pendientes(integer),
    fila.confirmar_registros_mantenimiento(bigint[]),
    fila.escribir_mantenimiento(bigint, text, text, text, jsonb),
    fila.encolar_aviso_semanal_mantenimiento(text, text, text, jsonb)
    TO gestion_tablero;

COMMIT;
