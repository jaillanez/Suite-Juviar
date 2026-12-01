-- DMZ: enlace por WhatsApp para elegir la clave (usuarios de Gestión y tablets de guardia).
--
--   * Cada tablet de guardia puede tener un celular (fila.guardia.celular, 549 + área + número).
--   * Al dar de alta o al pedir «Clave nueva», Gestión puede mandar por WhatsApp un ENLACE (no la
--     clave) para que la persona elija la suya. El mensaje va a la cola del personal
--     (fila.aviso_personal, tipo 'clave') con la plantilla enlace_clave_gestion o
--     enlace_clave_guardia; si Meta todavía no la aprobó, el bot manda el texto con el enlace.
--   * Tablets: el enlace lleva a /guardia/clave de la fila. Del código sólo se guarda el SHA-256
--     (fila.guardia_enlace_clave); sirve una vez, vence a las 24 horas y pedir otro anula los
--     anteriores. Usuarios de Gestión: el código vive en la base de usuarios de Gestión (igual
--     que «¿Olvidaste tu contraseña?»); acá sólo pasa el mensaje.
--   * El código viaja en la cola sólo hasta que el bot lo manda: apenas sale, o cuando el bot deja
--     de intentar (5 intentos o 2 horas), se borra del mensaje (texto y parámetros).
--
-- Gestión y el bot no escriben las tablas: usan las funciones de abajo, que validan y ponen límites.
-- Se aplica en la DMZ con el rol administrador ANTES de instalar Gestión, el bot y la fila nuevos
-- (los anteriores siguen andando con esto aplicado). Transaccional e idempotente.

BEGIN;

-- --- Celular de cada tablet de guardia ------------------------------------------------------

ALTER TABLE fila.guardia ADD COLUMN IF NOT EXISTS celular text
    CHECK (celular IS NULL OR celular ~ '^549[0-9]{10}$');

-- El CHECK de tipos de infra/035 no tiene nombre propio: se busca por su definición.
DO $$
DECLARE v_nombre text;
BEGIN
    FOR v_nombre IN
        SELECT c.conname FROM pg_constraint c
         WHERE c.conrelid = 'fila.guardia_evento'::regclass AND c.contype = 'c'
           AND pg_get_constraintdef(c.oid) LIKE '%''nueva_clave''%'
    LOOP
        EXECUTE format('ALTER TABLE fila.guardia_evento DROP CONSTRAINT %I', v_nombre);
    END LOOP;
END $$;
ALTER TABLE fila.guardia_evento ADD CONSTRAINT guardia_evento_tipo_valido CHECK (tipo IN (
    'alta', 'cambio', 'nueva_clave', 'baja', 'reactivada', 'celular', 'enlace_clave', 'clave_por_enlace'));

-- --- Enlaces para elegir la clave de una tablet ---------------------------------------------

CREATE TABLE IF NOT EXISTS fila.guardia_enlace_clave (
    token_hash text PRIMARY KEY CHECK (token_hash ~ '^[0-9a-f]{64}$'),  -- SHA-256 del código
    usuario text NOT NULL REFERENCES fila.guardia(usuario),
    aviso_id bigint REFERENCES fila.aviso_personal(id),
    creado_por text NOT NULL,
    creado_en timestamptz NOT NULL DEFAULT now(),
    vence timestamptz NOT NULL,
    usado_en timestamptz,
    anulado_en timestamptz
);
CREATE INDEX IF NOT EXISTS ix_guardia_enlace_clave_usuario ON fila.guardia_enlace_clave (usuario, creado_en DESC);

-- --- Cola de mensajes al personal: tipo 'clave' ---------------------------------------------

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
    CHECK (tipo IN ('micro', 'certificado', 'mantenimiento', 'semanal', 'clave'));
ALTER TABLE fila.aviso_personal ADD CONSTRAINT aviso_personal_datos_por_tipo CHECK (
    (tipo = 'micro' AND aviso_micro_id IS NOT NULL AND recorrido IS NOT NULL)
    OR (tipo = 'certificado' AND mensaje_rrhh_id IS NOT NULL AND texto IS NOT NULL)
    OR (tipo = 'mantenimiento' AND registro_id IS NOT NULL AND texto IS NOT NULL)
    OR (tipo = 'semanal' AND texto IS NOT NULL AND clave IS NOT NULL)
    OR (tipo = 'clave' AND texto IS NOT NULL AND plantilla IS NOT NULL));

-- Texto que queda en la cola cuando se borra el código.
CREATE OR REPLACE FUNCTION fila._texto_enlace_borrado() RETURNS text
LANGUAGE sql IMMUTABLE AS $$ SELECT 'Enlace para elegir la clave (el código ya no se guarda).'::text $$;

-- El worker toma los mensajes al personal (igual que en 047) y además:
--   * los enlaces de clave se intentan durante 2 horas;
--   * los que ya no se van a intentar (5 intentos o 2 horas) pierden el código.
CREATE OR REPLACE FUNCTION fila.tomar_avisos_personal(p_lote integer)
RETURNS TABLE (id bigint, telefono text, tipo text, recorrido text, texto text, opciones jsonb,
               plantilla text, parametros jsonb)
LANGUAGE sql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    WITH vencidos AS (
        UPDATE fila.aviso_personal v
           SET texto = fila._texto_enlace_borrado(), parametros = NULL,
               ultimo_error = COALESCE(v.ultimo_error, 'no salió a tiempo')
         WHERE v.tipo = 'clave' AND v.enviado_en IS NULL AND v.parametros IS NOT NULL
           AND (v.intentos >= 5 OR v.creado_en <= now() - interval '2 hours')
        RETURNING v.id
    )
    UPDATE fila.aviso_personal a
       SET tomado_en = now(), intentos = a.intentos + 1
     WHERE a.id IN (
        SELECT x.id FROM fila.aviso_personal x
         WHERE x.enviado_en IS NULL AND x.intentos < 5
           AND (x.tomado_en IS NULL OR x.tomado_en < now() - interval '2 minutes')
           AND x.creado_en > now() - CASE x.tipo WHEN 'micro' THEN interval '30 minutes'
                                                 WHEN 'semanal' THEN interval '12 hours'
                                                 WHEN 'clave' THEN interval '2 hours'
                                                 ELSE interval '23 hours' END
           AND (x.tipo <> 'clave' OR x.parametros IS NOT NULL)
         ORDER BY x.creado_en LIMIT LEAST(GREATEST(p_lote, 1), 50)
         FOR UPDATE SKIP LOCKED)
    RETURNING a.id, a.telefono, a.tipo, a.recorrido, a.texto, a.opciones, a.plantilla, a.parametros;
$$;

-- Igual que en 042 y 043, y además: un enlace de clave que ya salió (o que no se va a intentar
-- más) pierde el código.
CREATE OR REPLACE FUNCTION fila.marcar_aviso_personal(p_id bigint, p_wamid text, p_error text)
RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    UPDATE fila.aviso_personal
       SET enviado_en = CASE WHEN p_error IS NULL THEN now() END,
           wamid = left(p_wamid, 200), ultimo_error = left(p_error, 300)
     WHERE id = p_id AND enviado_en IS NULL;
    UPDATE fila.aviso_personal SET texto = fila._texto_enlace_borrado(), parametros = NULL
     WHERE id = p_id AND tipo = 'clave' AND parametros IS NOT NULL AND (enviado_en IS NOT NULL OR intentos >= 5);
$$;

CREATE OR REPLACE FUNCTION fila.marcar_aviso_personal(p_id bigint, p_wamid text, p_error text, p_nota text)
RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    UPDATE fila.aviso_personal
       SET enviado_en = CASE WHEN p_error IS NULL THEN now() END,
           wamid = left(p_wamid, 200), ultimo_error = left(COALESCE(p_error, p_nota), 300)
     WHERE id = p_id AND enviado_en IS NULL;
    UPDATE fila.aviso_personal SET texto = fila._texto_enlace_borrado(), parametros = NULL
     WHERE id = p_id AND tipo = 'clave' AND parametros IS NOT NULL AND (enviado_en IS NOT NULL OR intentos >= 5);
$$;

-- Parámetros de las plantillas enlace_clave_*: [a qué da acceso, usuario, código] (el código es
-- el sufijo del botón).
CREATE OR REPLACE FUNCTION fila._parametros_enlace_validos(p_parametros jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path = fila, pg_temp AS $$
    SELECT p_parametros IS NOT NULL AND jsonb_typeof(p_parametros) = 'array'
       AND jsonb_array_length(p_parametros) = 3
       AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(p_parametros) o
                        WHERE jsonb_typeof(o) <> 'string' OR length(o #>> '{}') NOT BETWEEN 1 AND 200)
       AND (p_parametros ->> 2) ~ '^[A-Za-z0-9_-]{40,100}$'
$$;

-- Un mensaje anterior con un enlace para la misma cuenta que todavía no salió ya no sirve: no se
-- manda y pierde el código.
CREATE OR REPLACE FUNCTION fila._descartar_enlaces_pendientes(p_telefono text, p_plantilla text, p_usuario text)
RETURNS void
LANGUAGE sql SET search_path = fila, pg_temp AS $$
    UPDATE fila.aviso_personal
       SET intentos = 5, ultimo_error = 'reemplazado por un enlace más nuevo',
           texto = fila._texto_enlace_borrado(), parametros = NULL
     WHERE tipo = 'clave' AND enviado_en IS NULL AND parametros IS NOT NULL
       AND telefono = p_telefono AND plantilla = p_plantilla AND parametros ->> 1 = p_usuario;
$$;


-- === Gestión ===============================================================================

-- Enlace para un usuario de Gestión: el código ya está guardado (sólo el resumen) en la base de
-- usuarios de Gestión. Límite: 5 por celular y 60 en total por hora.
CREATE OR REPLACE FUNCTION fila.encolar_enlace_clave(
    p_telefono text, p_plantilla text, p_texto text, p_parametros jsonb
) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v_id bigint;
BEGIN
    IF p_telefono IS NULL OR p_telefono !~ '^549[0-9]{10}$' THEN
        RAISE EXCEPTION 'el celular no es válido' USING ERRCODE = 'P0001';
    END IF;
    IF p_plantilla IS DISTINCT FROM 'enlace_clave_gestion' THEN
        RAISE EXCEPTION 'plantilla desconocida' USING ERRCODE = 'P0001';
    END IF;
    IF p_texto IS NULL OR length(btrim(p_texto)) NOT BETWEEN 1 AND 1500 THEN
        RAISE EXCEPTION 'falta el texto del mensaje' USING ERRCODE = 'P0001';
    END IF;
    IF NOT fila._parametros_enlace_validos(p_parametros) THEN
        RAISE EXCEPTION 'datos del enlace inválidos' USING ERRCODE = 'P0001';
    END IF;
    IF (SELECT count(*) FROM fila.aviso_personal
         WHERE tipo = 'clave' AND telefono = p_telefono AND creado_en > now() - interval '1 hour') >= 5 THEN
        RAISE EXCEPTION 'ya se mandaron 5 enlaces a ese celular en la última hora; esperá un rato' USING ERRCODE = 'P0001';
    END IF;
    IF (SELECT count(*) FROM fila.aviso_personal
         WHERE tipo = 'clave' AND creado_en > now() - interval '1 hour') >= 60 THEN
        RAISE EXCEPTION 'se llegó al tope de enlaces por hora; esperá un rato' USING ERRCODE = 'P0001';
    END IF;
    PERFORM fila._descartar_enlaces_pendientes(p_telefono, p_plantilla, p_parametros ->> 1);
    INSERT INTO fila.aviso_personal (tipo, telefono, texto, plantilla, parametros)
    VALUES ('clave', p_telefono, left(p_texto, 1500), p_plantilla, p_parametros)
    RETURNING id INTO v_id;
    RETURN v_id;
END $$;

-- Cómo va cada envío de enlace: 'enviado', 'fallo' (5 intentos o 2 horas sin salir) o 'pendiente'.
CREATE OR REPLACE FUNCTION fila.estado_envios_clave(p_ids bigint[])
RETURNS TABLE (id bigint, estado text, momento timestamptz, detalle text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    SELECT a.id,
           CASE WHEN a.enviado_en IS NOT NULL THEN 'enviado'
                WHEN a.intentos >= 5 OR a.creado_en <= now() - interval '2 hours' THEN 'fallo'
                ELSE 'pendiente' END,
           COALESCE(a.enviado_en, a.creado_en),
           a.ultimo_error
      FROM fila.aviso_personal a
     WHERE a.tipo = 'clave' AND a.id = ANY(p_ids[1:500])
$$;

-- Celular de una tablet (NULL lo borra). En el historial quedan sólo los últimos 4 números.
CREATE OR REPLACE FUNCTION fila.celular_guardia(p_usuario text, p_celular text, p_actor text)
RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v fila.guardia;
    v_celular text := NULLIF(btrim(COALESCE(p_celular, '')), '');
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién hace el cambio' USING ERRCODE = 'P0001';
    END IF;
    IF v_celular IS NOT NULL AND v_celular !~ '^549[0-9]{10}$' THEN
        RAISE EXCEPTION 'el celular no es válido' USING ERRCODE = 'P0001';
    END IF;
    SELECT * INTO v FROM fila.guardia g WHERE g.usuario = p_usuario FOR UPDATE;
    IF v.usuario IS NULL THEN
        RAISE EXCEPTION 'ese usuario no existe' USING ERRCODE = 'P0001';
    END IF;
    IF v.celular IS NOT DISTINCT FROM v_celular THEN
        RETURN;
    END IF;
    UPDATE fila.guardia SET celular = v_celular WHERE usuario = p_usuario;
    INSERT INTO fila.guardia_evento (usuario, tipo, actor, detalle)
    VALUES (p_usuario, 'celular', left(p_actor, 100), jsonb_build_object(
        'celular_antes', CASE WHEN v.celular IS NULL THEN NULL ELSE '…' || right(v.celular, 4) END,
        'celular_despues', CASE WHEN v_celular IS NULL THEN NULL ELSE '…' || right(v_celular, 4) END));
END $$;

-- Clave nueva por enlace: deja una clave al azar que nadie conoce (llega ya como hash), reactiva
-- la tablet, cierra sus sesiones, anula los enlaces anteriores, guarda el resumen del código nuevo
-- (vence a las 24 horas) y deja el WhatsApp en la cola. Todo junto o nada. Límite: 5 por hora
-- por tablet. Devuelve el número de aviso y los últimos 4 números del celular.
CREATE OR REPLACE FUNCTION fila.enlace_clave_guardia(
    p_usuario text, p_token_hash text, p_clave_hash text, p_texto text, p_parametros jsonb, p_actor text
) RETURNS TABLE (aviso bigint, ultimos text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v fila.guardia;
    v_aviso bigint;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién hace el cambio' USING ERRCODE = 'P0001';
    END IF;
    IF p_token_hash IS NULL OR p_token_hash !~ '^[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'código inválido' USING ERRCODE = 'P0001';
    END IF;
    IF p_clave_hash IS NULL OR p_clave_hash !~ '^pbkdf2_sha256\$' THEN
        RAISE EXCEPTION 'clave inválida' USING ERRCODE = 'P0001';
    END IF;
    IF p_texto IS NULL OR length(btrim(p_texto)) NOT BETWEEN 1 AND 1500 THEN
        RAISE EXCEPTION 'falta el texto del mensaje' USING ERRCODE = 'P0001';
    END IF;
    IF NOT fila._parametros_enlace_validos(p_parametros) OR p_parametros ->> 1 IS DISTINCT FROM p_usuario THEN
        RAISE EXCEPTION 'datos del enlace inválidos' USING ERRCODE = 'P0001';
    END IF;
    SELECT * INTO v FROM fila.guardia g WHERE g.usuario = p_usuario FOR UPDATE;
    IF v.usuario IS NULL THEN
        RAISE EXCEPTION 'ese usuario no existe' USING ERRCODE = 'P0001';
    END IF;
    IF v.celular IS NULL THEN
        RAISE EXCEPTION 'la tablet no tiene celular cargado' USING ERRCODE = 'P0001';
    END IF;
    IF (SELECT count(*) FROM fila.guardia_enlace_clave x
         WHERE x.usuario = p_usuario AND x.creado_en > now() - interval '1 hour') >= 5 THEN
        RAISE EXCEPTION 'ya se mandaron 5 enlaces para esta tablet en la última hora; esperá un rato' USING ERRCODE = 'P0001';
    END IF;
    IF (SELECT count(*) FROM fila.aviso_personal
         WHERE tipo = 'clave' AND creado_en > now() - interval '1 hour') >= 60 THEN
        RAISE EXCEPTION 'se llegó al tope de enlaces por hora; esperá un rato' USING ERRCODE = 'P0001';
    END IF;
    UPDATE fila.guardia SET clave_hash = p_clave_hash, debe_cambiar_clave = true, activo = true
     WHERE usuario = p_usuario;
    PERFORM fila._cerrar_sesiones_guardia(p_usuario);
    UPDATE fila.guardia_enlace_clave SET anulado_en = now()
     WHERE usuario = p_usuario AND usado_en IS NULL AND anulado_en IS NULL;
    PERFORM fila._descartar_enlaces_pendientes(v.celular, 'enlace_clave_guardia', p_usuario);
    INSERT INTO fila.aviso_personal (tipo, telefono, texto, plantilla, parametros)
    VALUES ('clave', v.celular, left(p_texto, 1500), 'enlace_clave_guardia', p_parametros)
    RETURNING id INTO v_aviso;
    INSERT INTO fila.guardia_enlace_clave (token_hash, usuario, aviso_id, creado_por, vence)
    VALUES (p_token_hash, p_usuario, v_aviso, left(p_actor, 100), now() + interval '24 hours');
    INSERT INTO fila.guardia_evento (usuario, tipo, actor, detalle)
    VALUES (p_usuario, 'enlace_clave', left(p_actor, 100), jsonb_build_object(
        'celular', '…' || right(v.celular, 4), 'reactivada', NOT v.activo));
    RETURN QUERY SELECT v_aviso, right(v.celular, 4);
END $$;


-- === Fila (página pública /guardia/clave) ==================================================

-- Canje del enlace: si el código está vigente (no usado, no anulado, no vencido) y la tablet
-- está activa, deja la clave elegida (llega como hash), ya no pide cambiarla, cierra las sesiones
-- y anula el enlace y los demás de esa tablet. Si no, no devuelve nada (no dice por qué).
CREATE OR REPLACE FUNCTION fila.canjear_enlace_clave_guardia(p_token_hash text, p_clave_hash text)
RETURNS TABLE (cuenta text, bodega text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v_enlace fila.guardia_enlace_clave;
    v fila.guardia;
BEGIN
    IF p_clave_hash IS NULL OR p_clave_hash !~ '^pbkdf2_sha256\$' THEN
        RAISE EXCEPTION 'clave inválida' USING ERRCODE = 'P0001';
    END IF;
    IF p_token_hash IS NULL OR p_token_hash !~ '^[0-9a-f]{64}$' THEN
        RETURN;
    END IF;
    SELECT * INTO v_enlace FROM fila.guardia_enlace_clave x WHERE x.token_hash = p_token_hash FOR UPDATE;
    IF v_enlace.token_hash IS NULL OR v_enlace.usado_en IS NOT NULL OR v_enlace.anulado_en IS NOT NULL
       OR v_enlace.vence <= now() THEN
        RETURN;
    END IF;
    SELECT * INTO v FROM fila.guardia g WHERE g.usuario = v_enlace.usuario FOR UPDATE;
    IF v.usuario IS NULL OR NOT v.activo THEN
        RETURN;
    END IF;
    UPDATE fila.guardia_enlace_clave SET usado_en = now() WHERE token_hash = p_token_hash;
    UPDATE fila.guardia_enlace_clave SET anulado_en = now()
     WHERE usuario = v.usuario AND usado_en IS NULL AND anulado_en IS NULL;
    UPDATE fila.guardia SET clave_hash = p_clave_hash, debe_cambiar_clave = false WHERE usuario = v.usuario;
    PERFORM fila._cerrar_sesiones_guardia(v.usuario);
    INSERT INTO fila.guardia_evento (usuario, tipo, actor) VALUES (v.usuario, 'clave_por_enlace', 'enlace por WhatsApp');
    RETURN QUERY SELECT v.usuario, v.sede;
END $$;


-- === Permisos ==============================================================================

REVOKE ALL ON FUNCTION fila._texto_enlace_borrado(),
    fila._parametros_enlace_validos(jsonb),
    fila._descartar_enlaces_pendientes(text, text, text),
    fila.encolar_enlace_clave(text, text, text, jsonb),
    fila.estado_envios_clave(bigint[]),
    fila.celular_guardia(text, text, text),
    fila.enlace_clave_guardia(text, text, text, text, jsonb, text),
    fila.canjear_enlace_clave_guardia(text, text)
    FROM PUBLIC;

GRANT EXECUTE ON FUNCTION fila.encolar_enlace_clave(text, text, text, jsonb),
    fila.estado_envios_clave(bigint[]),
    fila.celular_guardia(text, text, text),
    fila.enlace_clave_guardia(text, text, text, text, jsonb, text)
    TO gestion_tablero;
GRANT SELECT (celular) ON fila.guardia TO gestion_tablero;
-- Nunca el resumen del código.
GRANT SELECT (usuario, aviso_id, creado_por, creado_en, vence, usado_en, anulado_en)
    ON fila.guardia_enlace_clave TO gestion_tablero;

GRANT EXECUTE ON FUNCTION fila.canjear_enlace_clave_guardia(text, text) TO fila_guardia;

COMMIT;
