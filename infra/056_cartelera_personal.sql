-- DMZ: Cartelera digital para el personal, con confirmación de lectura.
--
--   * RRHH publica un aviso en Gestión (título, texto, un adjunto opcional, vigencia y si pide
--     confirmación). Gestión lo deja acá (fila.cartelera_aviso) para que el enlace personal lo
--     pueda mostrar desde afuera.
--   * Cada persona que lo recibe tiene una fila en fila.cartelera_destinatario con el SHA-256 de
--     su código personal (el código nunca se guarda acá). Reenviar cambia el código: el enlace
--     anterior deja de servir.
--   * Por WhatsApp (uno por persona: no hay grupos) el aviso va a la cola de mensajes al personal
--     (fila.aviso_personal, tipo 'cartelera') con la plantilla aviso_cartelera de Meta; el worker
--     del bot lo manda como los demás. Por mail lo manda Gestión, con el mismo enlace.
--   * La persona confirma tocando «Leído» (o respondiendo «Leído» o «1») en WhatsApp, o desde el
--     enlace (página /cartelera de la fila). Queda quién y cuándo, y por dónde.
--   * Si Meta avisa que el mensaje se entregó, el webhook lo anota (fila.aviso_personal.entregado_en).
--   * Un aviso vencido o dado de baja deja de mostrarse en el enlace y ya no se confirma.
--
-- Gestión, el bot, el webhook y la página pública no escriben las tablas: usan las funciones de
-- abajo, que validan y ponen límites. Se aplica en la DMZ con el rol administrador ANTES de
-- instalar Gestión, el bot y la fila nuevos (los anteriores siguen andando con esto aplicado).
-- Transaccional e idempotente.

BEGIN;

-- --- Avisos y destinatarios --------------------------------------------------------------

CREATE TABLE IF NOT EXISTS fila.cartelera_aviso (
    ref text PRIMARY KEY CHECK (ref ~ '^[0-9a-f]{32}$'),  -- el número del aviso en Gestión
    remitente text NOT NULL CHECK (length(btrim(remitente)) BETWEEN 2 AND 60),
    titulo text NOT NULL CHECK (length(btrim(titulo)) BETWEEN 3 AND 120),
    texto text NOT NULL CHECK (length(btrim(texto)) BETWEEN 1 AND 4000),
    adjunto bytea CHECK (adjunto IS NULL OR octet_length(adjunto) BETWEEN 100 AND 10485760),
    adjunto_tipo text CHECK (adjunto_tipo IS NULL OR adjunto_tipo IN (
        'application/pdf', 'image/jpeg', 'image/png', 'image/webp')),
    adjunto_nombre text CHECK (adjunto_nombre IS NULL OR length(adjunto_nombre) BETWEEN 1 AND 120),
    vigente_desde date NOT NULL,
    vigente_hasta date NOT NULL,
    pide_confirmacion boolean NOT NULL DEFAULT true,
    creado_por text NOT NULL,
    creado_en timestamptz NOT NULL DEFAULT now(),
    retirado_por text,
    retirado_en timestamptz,
    CHECK (vigente_hasta >= vigente_desde),
    CHECK ((adjunto IS NULL) = (adjunto_tipo IS NULL))
);

CREATE TABLE IF NOT EXISTS fila.cartelera_destinatario (
    id bigserial PRIMARY KEY,
    aviso_ref text NOT NULL REFERENCES fila.cartelera_aviso(ref),
    empresa text NOT NULL CHECK (empresa ~ '^[A-Z]{2,20}$'),
    legajo text NOT NULL CHECK (legajo ~ '^[0-9A-Za-z-]{1,20}$'),
    nombre text NOT NULL CHECK (length(btrim(nombre)) BETWEEN 1 AND 120),
    canal text NOT NULL CHECK (canal IN ('whatsapp', 'mail')),
    telefono text CHECK (telefono IS NULL OR telefono ~ '^[0-9]{8,20}$'),
    token_hash text NOT NULL UNIQUE CHECK (token_hash ~ '^[0-9a-f]{64}$'),  -- SHA-256 del código
    envios integer NOT NULL DEFAULT 1 CHECK (envios BETWEEN 1 AND 100),
    creado_en timestamptz NOT NULL DEFAULT now(),
    actualizado_en timestamptz NOT NULL DEFAULT now(),
    leido_en timestamptz,
    leido_por text CHECK (leido_por IS NULL OR leido_por IN ('whatsapp', 'enlace')),
    UNIQUE (aviso_ref, empresa, legajo),
    CHECK (canal <> 'whatsapp' OR telefono IS NOT NULL),
    CHECK ((leido_en IS NULL) = (leido_por IS NULL))
);
CREATE INDEX IF NOT EXISTS ix_cartelera_destinatario_telefono ON fila.cartelera_destinatario (telefono, actualizado_en DESC)
    WHERE leido_en IS NULL AND telefono IS NOT NULL;

-- --- Cola de mensajes al personal: tipo 'cartelera' -------------------------------------

ALTER TABLE fila.aviso_personal ADD COLUMN IF NOT EXISTS cartelera_id bigint REFERENCES fila.cartelera_destinatario(id);
-- Cuándo Meta avisó que el mensaje llegó al celular (sólo si el canal lo informa).
ALTER TABLE fila.aviso_personal ADD COLUMN IF NOT EXISTS entregado_en timestamptz;
CREATE INDEX IF NOT EXISTS ix_aviso_personal_cartelera ON fila.aviso_personal (cartelera_id, id DESC)
    WHERE cartelera_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_aviso_personal_wamid ON fila.aviso_personal (wamid)
    WHERE wamid IS NOT NULL AND tipo = 'cartelera';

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
    CHECK (tipo IN ('micro', 'certificado', 'mantenimiento', 'semanal', 'clave', 'ot', 'cartelera'));
ALTER TABLE fila.aviso_personal ADD CONSTRAINT aviso_personal_datos_por_tipo CHECK (
    (tipo = 'micro' AND aviso_micro_id IS NOT NULL AND recorrido IS NOT NULL)
    OR (tipo = 'certificado' AND mensaje_rrhh_id IS NOT NULL AND texto IS NOT NULL)
    OR (tipo = 'mantenimiento' AND registro_id IS NOT NULL AND texto IS NOT NULL)
    OR (tipo = 'semanal' AND texto IS NOT NULL AND clave IS NOT NULL)
    OR (tipo = 'clave' AND texto IS NOT NULL AND plantilla IS NOT NULL)
    OR (tipo = 'ot' AND texto IS NOT NULL AND plantilla IS NOT NULL AND clave IS NOT NULL)
    OR (tipo = 'cartelera' AND cartelera_id IS NOT NULL AND texto IS NOT NULL AND plantilla IS NOT NULL
        AND parametros IS NOT NULL AND clave IS NOT NULL));


-- --- Ayudas --------------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION fila._cartelera_hoy() RETURNS date
LANGUAGE sql STABLE AS $$ SELECT (now() AT TIME ZONE 'America/Argentina/San_Juan')::date $$;

-- El tipo del adjunto por sus primeros bytes (no por lo que dice el nombre).
CREATE OR REPLACE FUNCTION fila._cartelera_tipo_real(p bytea) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
        WHEN substring(p FROM 1 FOR 5) = '\x255044462d'::bytea THEN 'application/pdf'
        WHEN substring(p FROM 1 FOR 3) = '\xffd8ff'::bytea THEN 'image/jpeg'
        WHEN substring(p FROM 1 FOR 8) = '\x89504e470d0a1a0a'::bytea THEN 'image/png'
        WHEN substring(p FROM 1 FOR 4) = '\x52494646'::bytea AND substring(p FROM 9 FOR 4) = '\x57454250'::bytea
            THEN 'image/webp'
    END
$$;

-- El aviso se ve (y se confirma) desde su primer día hasta el último, si no se dio de baja.
CREATE OR REPLACE FUNCTION fila._cartelera_vigente(a fila.cartelera_aviso) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT a.retirado_en IS NULL AND fila._cartelera_hoy() BETWEEN a.vigente_desde AND a.vigente_hasta
$$;


-- === Gestión ===============================================================================

-- Deja el aviso en la DMZ. Una vez publicado no cambia: volver a llamarla no hace nada.
CREATE OR REPLACE FUNCTION fila.cartelera_publicar(
    p_ref text, p_remitente text, p_titulo text, p_texto text, p_adjunto bytea, p_adjunto_tipo text,
    p_adjunto_nombre text, p_desde date, p_hasta date, p_pide_confirmacion boolean, p_actor text
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién publica' USING ERRCODE = 'P0001';
    END IF;
    IF p_ref IS NULL OR p_ref !~ '^[0-9a-f]{32}$' THEN
        RAISE EXCEPTION 'número de aviso inválido' USING ERRCODE = 'P0001';
    END IF;
    IF p_desde IS NULL OR p_hasta IS NULL OR p_hasta < p_desde THEN
        RAISE EXCEPTION 'la vigencia no es válida' USING ERRCODE = 'P0001';
    END IF;
    IF p_hasta < fila._cartelera_hoy() THEN
        RAISE EXCEPTION 'el aviso ya está vencido' USING ERRCODE = 'P0001';
    END IF;
    IF p_adjunto IS NOT NULL AND fila._cartelera_tipo_real(p_adjunto) IS DISTINCT FROM p_adjunto_tipo THEN
        RAISE EXCEPTION 'el adjunto tiene que ser un PDF o una imagen (JPG, PNG o WEBP)' USING ERRCODE = 'P0001';
    END IF;
    INSERT INTO fila.cartelera_aviso (ref, remitente, titulo, texto, adjunto, adjunto_tipo, adjunto_nombre,
                                      vigente_desde, vigente_hasta, pide_confirmacion, creado_por)
    VALUES (p_ref, btrim(p_remitente), btrim(p_titulo), btrim(p_texto), p_adjunto,
            CASE WHEN p_adjunto IS NULL THEN NULL ELSE p_adjunto_tipo END,
            CASE WHEN p_adjunto IS NULL THEN NULL ELSE left(btrim(p_adjunto_nombre), 120) END,
            p_desde, p_hasta, COALESCE(p_pide_confirmacion, true), left(p_actor, 100))
    ON CONFLICT (ref) DO NOTHING;
    RETURN FOUND;
END $$;

-- Dar de baja: el enlace deja de mostrarlo y lo que todavía no salió por WhatsApp ya no sale.
CREATE OR REPLACE FUNCTION fila.cartelera_retirar(p_ref text, p_actor text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién da de baja' USING ERRCODE = 'P0001';
    END IF;
    UPDATE fila.cartelera_aviso SET retirado_en = now(), retirado_por = left(p_actor, 100)
     WHERE ref = p_ref AND retirado_en IS NULL;
    UPDATE fila.aviso_personal a SET intentos = 5, ultimo_error = 'aviso dado de baja'
      FROM fila.cartelera_destinatario d
     WHERE a.cartelera_id = d.id AND d.aviso_ref = p_ref AND a.tipo = 'cartelera' AND a.enviado_en IS NULL;
END $$;

-- Alta (o reenvío) de una persona: guarda el resumen de su código personal nuevo (el anterior deja
-- de servir) y, si tenía un WhatsApp de este aviso sin salir, ese ya no sale. Por WhatsApp, el
-- celular tiene que estar activo en «Personal en el bot» con ese legajo. Devuelve el número.
CREATE OR REPLACE FUNCTION fila.cartelera_destinatario(
    p_ref text, p_empresa text, p_legajo text, p_nombre text, p_canal text, p_telefono text, p_token_hash text
) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v_aviso fila.cartelera_aviso;
    v_id bigint;
BEGIN
    SELECT * INTO v_aviso FROM fila.cartelera_aviso WHERE ref = p_ref;
    IF v_aviso.ref IS NULL THEN
        RAISE EXCEPTION 'ese aviso no está publicado' USING ERRCODE = 'P0001';
    END IF;
    IF v_aviso.retirado_en IS NOT NULL OR v_aviso.vigente_hasta < fila._cartelera_hoy() THEN
        RAISE EXCEPTION 'el aviso está vencido o dado de baja' USING ERRCODE = 'P0001';
    END IF;
    IF p_token_hash IS NULL OR p_token_hash !~ '^[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'código inválido' USING ERRCODE = 'P0001';
    END IF;
    IF p_canal = 'whatsapp' AND NOT EXISTS (
            SELECT 1 FROM consulta.telefono_personal tp
             WHERE tp.telefono = p_telefono AND tp.activo AND tp.legajo = p_legajo AND tp.empresa = p_empresa) THEN
        RAISE EXCEPTION 'ese celular no está activo en Personal en el bot para ese legajo' USING ERRCODE = 'P0001';
    END IF;
    INSERT INTO fila.cartelera_destinatario AS d (aviso_ref, empresa, legajo, nombre, canal, telefono, token_hash)
    VALUES (p_ref, p_empresa, p_legajo, left(btrim(p_nombre), 120), p_canal,
            CASE WHEN p_canal = 'whatsapp' THEN p_telefono END, p_token_hash)
    ON CONFLICT (aviso_ref, empresa, legajo) DO UPDATE
       SET token_hash = EXCLUDED.token_hash, canal = EXCLUDED.canal, telefono = EXCLUDED.telefono,
           nombre = EXCLUDED.nombre, envios = LEAST(d.envios + 1, 100), actualizado_en = now()
    RETURNING d.id INTO v_id;
    UPDATE fila.aviso_personal SET intentos = 5, ultimo_error = 'reemplazado por un reenvío'
     WHERE cartelera_id = v_id AND tipo = 'cartelera' AND enviado_en IS NULL;
    RETURN v_id;
END $$;

-- Deja el WhatsApp en la cola del bot. Parámetros de la plantilla: [remitente, título, código]
-- (el código es el final del enlace del botón y tiene que ser el de esa persona). Tope de
-- seguridad: 2000 por hora (el tope de todos los días lo pone Gestión, en Parámetros).
CREATE OR REPLACE FUNCTION fila.cartelera_encolar(p_destinatario bigint, p_texto text, p_parametros jsonb)
RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v fila.cartelera_destinatario;
    v_id bigint;
BEGIN
    SELECT * INTO v FROM fila.cartelera_destinatario WHERE id = p_destinatario;
    IF v.id IS NULL OR v.canal <> 'whatsapp' THEN
        RAISE EXCEPTION 'esa persona no recibe el aviso por WhatsApp' USING ERRCODE = 'P0001';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM consulta.telefono_personal tp WHERE tp.telefono = v.telefono AND tp.activo) THEN
        RAISE EXCEPTION 'ese celular no está activo en Personal en el bot' USING ERRCODE = 'P0001';
    END IF;
    IF p_texto IS NULL OR length(btrim(p_texto)) NOT BETWEEN 1 AND 1500 THEN
        RAISE EXCEPTION 'falta el texto del mensaje' USING ERRCODE = 'P0001';
    END IF;
    IF p_parametros IS NULL OR jsonb_typeof(p_parametros) <> 'array' OR jsonb_array_length(p_parametros) <> 3
       OR EXISTS (SELECT 1 FROM jsonb_array_elements(p_parametros) o
                   WHERE jsonb_typeof(o) <> 'string' OR length(o #>> '{}') NOT BETWEEN 1 AND 200)
       OR (p_parametros ->> 2) !~ '^[A-Za-z0-9_-]{40,100}$'
       OR encode(sha256(convert_to(p_parametros ->> 2, 'UTF8')), 'hex') <> v.token_hash THEN
        RAISE EXCEPTION 'parámetros inválidos' USING ERRCODE = 'P0001';
    END IF;
    IF (SELECT count(*) FROM fila.aviso_personal
         WHERE tipo = 'cartelera' AND creado_en > now() - interval '1 hour') >= 2000 THEN
        RAISE EXCEPTION 'tope de avisos de la cartelera por hora' USING ERRCODE = 'P0001';
    END IF;
    INSERT INTO fila.aviso_personal (tipo, telefono, texto, plantilla, parametros, clave, cartelera_id)
    VALUES ('cartelera', v.telefono, left(p_texto, 1500), 'aviso_cartelera', p_parametros,
            'cartelera:' || v.id || ':' || v.envios, v.id)
    ON CONFLICT (clave) WHERE clave IS NOT NULL DO NOTHING
    RETURNING id INTO v_id;
    IF v_id IS NULL THEN
        SELECT id INTO v_id FROM fila.aviso_personal WHERE clave = 'cartelera:' || v.id || ':' || v.envios;
    END IF;
    RETURN v_id;
END $$;

-- Cómo va cada persona de esos avisos: el último WhatsApp (si salió, si llegó, si falló) y si leyó.
CREATE OR REPLACE FUNCTION fila.cartelera_estado(p_refs text[])
RETURNS TABLE (aviso_ref text, empresa text, legajo text, canal text, envios integer, enviado_en timestamptz,
               entregado_en timestamptz, fallo boolean, error text, leido_en timestamptz, leido_por text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    SELECT d.aviso_ref, d.empresa, d.legajo, d.canal, d.envios, a.enviado_en, a.entregado_en,
           (a.id IS NOT NULL AND a.enviado_en IS NULL
            AND (a.intentos >= 5 OR a.creado_en <= now() - interval '23 hours')),
           a.ultimo_error, d.leido_en, d.leido_por
      FROM fila.cartelera_destinatario d
      LEFT JOIN LATERAL (
          SELECT x.id, x.enviado_en, x.entregado_en, x.intentos, x.creado_en, x.ultimo_error
            FROM fila.aviso_personal x
           WHERE x.cartelera_id = d.id AND x.tipo = 'cartelera'
           ORDER BY x.id DESC LIMIT 1) a ON true
     WHERE d.aviso_ref = ANY(p_refs[1:200])
$$;


-- === Bot ===================================================================================

-- La persona respondió «Leído» (o «1», o tocó el botón de la plantilla). Con p_aviso (el número
-- del mensaje que traía el botón) confirma ese aviso; sin él, el último que le llegó y no leyó.
-- Sin filas: no tenía nada para confirmar. Estado: 'leido', 'ya_leido' o 'vencido'.
CREATE OR REPLACE FUNCTION fila.confirmar_lectura_cartelera(p_telefono text, p_aviso bigint)
RETURNS TABLE (estado text, titulo text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
#variable_conflict use_column
DECLARE
    v_dest fila.cartelera_destinatario;
    v_aviso fila.cartelera_aviso;
BEGIN
    IF p_aviso IS NOT NULL THEN
        SELECT d.* INTO v_dest FROM fila.aviso_personal ap
          JOIN fila.cartelera_destinatario d ON d.id = ap.cartelera_id
         WHERE ap.id = p_aviso AND ap.tipo = 'cartelera' AND ap.telefono = p_telefono
         FOR UPDATE OF d;
    ELSE
        SELECT d.* INTO v_dest FROM fila.cartelera_destinatario d
          JOIN fila.cartelera_aviso a ON a.ref = d.aviso_ref
         WHERE d.telefono = p_telefono AND d.leido_en IS NULL AND fila._cartelera_vigente(a)
           AND EXISTS (SELECT 1 FROM fila.aviso_personal ap
                        WHERE ap.cartelera_id = d.id AND ap.tipo = 'cartelera' AND ap.enviado_en IS NOT NULL)
         ORDER BY d.actualizado_en DESC, d.id DESC
         LIMIT 1
         FOR UPDATE OF d;
    END IF;
    IF v_dest.id IS NULL THEN
        RETURN;
    END IF;
    SELECT * INTO v_aviso FROM fila.cartelera_aviso WHERE ref = v_dest.aviso_ref;
    IF v_dest.leido_en IS NOT NULL THEN
        RETURN QUERY SELECT 'ya_leido'::text, v_aviso.titulo;
    ELSIF NOT fila._cartelera_vigente(v_aviso) THEN
        RETURN QUERY SELECT 'vencido'::text, v_aviso.titulo;
    ELSE
        UPDATE fila.cartelera_destinatario SET leido_en = now(), leido_por = 'whatsapp' WHERE id = v_dest.id;
        RETURN QUERY SELECT 'leido'::text, v_aviso.titulo;
    END IF;
END $$;


-- === Página pública /cartelera (fila) ======================================================

-- El aviso del enlace personal, si está vigente. Si no pide confirmación, abrirlo ya cuenta
-- como leído. Si el código no sirve (o el aviso venció) no devuelve nada.
CREATE OR REPLACE FUNCTION fila.cartelera_ver(p_token_hash text)
RETURNS TABLE (remitente text, titulo text, texto text, vigente_desde date, vigente_hasta date,
               pide_confirmacion boolean, adjunto_tipo text, adjunto_nombre text, leido_en timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
#variable_conflict use_column
DECLARE
    v_dest fila.cartelera_destinatario;
    v_aviso fila.cartelera_aviso;
BEGIN
    IF p_token_hash IS NULL OR p_token_hash !~ '^[0-9a-f]{64}$' THEN
        RETURN;
    END IF;
    SELECT * INTO v_dest FROM fila.cartelera_destinatario d WHERE d.token_hash = p_token_hash;
    IF v_dest.id IS NULL THEN
        RETURN;
    END IF;
    SELECT * INTO v_aviso FROM fila.cartelera_aviso a WHERE a.ref = v_dest.aviso_ref;
    IF NOT fila._cartelera_vigente(v_aviso) THEN
        RETURN;
    END IF;
    IF NOT v_aviso.pide_confirmacion AND v_dest.leido_en IS NULL THEN
        UPDATE fila.cartelera_destinatario SET leido_en = now(), leido_por = 'enlace'
         WHERE id = v_dest.id AND leido_en IS NULL
        RETURNING cartelera_destinatario.leido_en INTO v_dest.leido_en;
    END IF;
    RETURN QUERY SELECT v_aviso.remitente, v_aviso.titulo, v_aviso.texto, v_aviso.vigente_desde,
                        v_aviso.vigente_hasta, v_aviso.pide_confirmacion, v_aviso.adjunto_tipo,
                        v_aviso.adjunto_nombre, v_dest.leido_en;
END $$;

CREATE OR REPLACE FUNCTION fila.cartelera_adjunto(p_token_hash text)
RETURNS TABLE (contenido bytea, tipo text, nombre text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    SELECT a.adjunto, a.adjunto_tipo, a.adjunto_nombre
      FROM fila.cartelera_destinatario d
      JOIN fila.cartelera_aviso a ON a.ref = d.aviso_ref
     WHERE p_token_hash ~ '^[0-9a-f]{64}$' AND d.token_hash = p_token_hash
       AND a.adjunto IS NOT NULL AND fila._cartelera_vigente(a)
$$;

-- «Ya lo leí» desde el enlace. Devuelve cuándo quedó leído (NULL si el enlace ya no sirve).
CREATE OR REPLACE FUNCTION fila.cartelera_confirmar_enlace(p_token_hash text) RETURNS timestamptz
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v_leido timestamptz;
BEGIN
    IF p_token_hash IS NULL OR p_token_hash !~ '^[0-9a-f]{64}$' THEN
        RETURN NULL;
    END IF;
    UPDATE fila.cartelera_destinatario d
       SET leido_en = COALESCE(d.leido_en, now()), leido_por = COALESCE(d.leido_por, 'enlace')
      FROM fila.cartelera_aviso a
     WHERE d.token_hash = p_token_hash AND a.ref = d.aviso_ref AND fila._cartelera_vigente(a)
    RETURNING d.leido_en INTO v_leido;
    RETURN v_leido;
END $$;


-- === Webhook ===============================================================================

-- Meta avisa que un mensaje llegó al celular («delivered» o «read»): sólo se anota en los de la
-- cartelera. Devuelve true si era uno de ellos y no estaba anotado.
CREATE OR REPLACE FUNCTION consulta.registrar_entrega_whatsapp(p_wamid text, p_momento timestamptz)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, fila, pg_temp AS $$
BEGIN
    IF p_wamid IS NULL OR length(p_wamid) NOT BETWEEN 1 AND 200 THEN
        RETURN false;
    END IF;
    UPDATE fila.aviso_personal
       SET entregado_en = LEAST(COALESCE(p_momento, now()), now())
     WHERE wamid = p_wamid AND tipo = 'cartelera' AND entregado_en IS NULL;
    RETURN FOUND;
END $$;


-- === Permisos ==============================================================================

REVOKE ALL ON FUNCTION fila._cartelera_hoy(),
    fila._cartelera_tipo_real(bytea),
    fila._cartelera_vigente(fila.cartelera_aviso),
    fila.cartelera_publicar(text, text, text, text, bytea, text, text, date, date, boolean, text),
    fila.cartelera_retirar(text, text),
    fila.cartelera_destinatario(text, text, text, text, text, text, text),
    fila.cartelera_encolar(bigint, text, jsonb),
    fila.cartelera_estado(text[]),
    fila.confirmar_lectura_cartelera(text, bigint),
    fila.cartelera_ver(text),
    fila.cartelera_adjunto(text),
    fila.cartelera_confirmar_enlace(text),
    consulta.registrar_entrega_whatsapp(text, timestamptz)
    FROM PUBLIC;

GRANT EXECUTE ON FUNCTION fila.cartelera_publicar(text, text, text, text, bytea, text, text, date, date, boolean, text),
    fila.cartelera_retirar(text, text),
    fila.cartelera_destinatario(text, text, text, text, text, text, text),
    fila.cartelera_encolar(bigint, text, jsonb),
    fila.cartelera_estado(text[])
    TO gestion_tablero;

GRANT EXECUTE ON FUNCTION fila.confirmar_lectura_cartelera(text, bigint) TO consulta_bot;

GRANT USAGE ON SCHEMA fila TO fila_publico;
GRANT EXECUTE ON FUNCTION fila.cartelera_ver(text), fila.cartelera_adjunto(text),
    fila.cartelera_confirmar_enlace(text)
    TO fila_publico;

GRANT EXECUTE ON FUNCTION consulta.registrar_entrega_whatsapp(text, timestamptz) TO consulta_webhook;

COMMIT;
