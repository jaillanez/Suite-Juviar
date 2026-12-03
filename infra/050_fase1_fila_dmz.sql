-- DMZ: Fase 1 de la fila de camiones y del bot.
--
--   C2  «Mis contactos» en el bot: quien administra los contactos de un productor invita a un
--       chofer o contratista desde WhatsApp y puede quitarlo. El número invitado NO queda
--       habilitado hasta que él mismo escribe al bot y acepta: nunca se da acceso a un número
--       cualquiera sin que su dueño lo confirme. Al aceptar queda con «ver informes» y recibe,
--       además, los avisos de turnos y los comprobantes de descarga del productor.
--       Gestión sigue siendo la dueña de los contactos: el publicador de contactos (base de
--       Suite) trae lo que se hizo por el bot (consulta.contacto_bot) y lo vuelve a publicar.
--   D2  Cuando la guardia (o Báscula desde Gestión) llama a un camión, se encola un WhatsApp
--       al celular que dejó el chofer: «pasá a báscula». Con plantilla camion_llamado; si Meta
--       todavía no la aprobó sale el texto (llega si el chofer escribió en las últimas 24 h).
--       Un aviso que no salió en 20 minutos, o de un camión que ya no está llamado, no se manda.
--   G1  Comprobante DDJJ automático: cuando aparece una descarga nueva de un productor, el bot
--       le manda el PDF una sola vez por CIU a cada celular con «ver informes».
--
-- La consola de la guardia (D1, leer el QR del ticket) no necesita cambios en la base.
-- Los cambios de la base de Suite van en infra/050_fase1_fila_suite.sql.
--
-- Se aplica en la DMZ con el rol administrador ANTES de instalar la versión nueva (el código
-- anterior sigue andando con esto aplicado). Transaccional e idempotente.

BEGIN;

-- ------------------------------------------------------------------------------------------
-- Celular como lo usa WhatsApp (549 + área + número), igual que terceros/telefono.py de Suite.
-- NULL si no es un celular argentino reconocible.
CREATE OR REPLACE FUNCTION consulta.celular_whatsapp(p_texto text) RETURNS text
LANGUAGE plpgsql IMMUTABLE SET search_path = consulta, pg_temp AS $$
DECLARE
    d text := regexp_replace(COALESCE(p_texto, ''), '\D', '', 'g');
    area integer;
BEGIN
    IF d = '' THEN
        RETURN NULL;
    END IF;
    IF left(d, 2) = '00' THEN
        d := substr(d, 3);
    END IF;
    IF left(d, 2) = '54' THEN
        d := substr(d, 3);
        IF left(d, 1) = '9' THEN
            d := substr(d, 2);
        END IF;
    END IF;
    IF left(d, 1) = '0' THEN
        d := substr(d, 2);
    END IF;
    IF length(d) = 12 THEN  -- con el 15 después del código de área
        FOREACH area IN ARRAY ARRAY[2, 3, 4] LOOP
            IF substr(d, area + 1, 2) = '15' THEN
                d := left(d, area) || substr(d, area + 3);
                EXIT;
            END IF;
        END LOOP;
    END IF;
    IF d !~ '^[0-9]{10}$' THEN
        RETURN NULL;
    END IF;
    RETURN '549' || d;
END $$;


-- ==========================================================================================
-- C2. Contactos que agrega o quita el productor desde el bot
-- ==========================================================================================

CREATE TABLE IF NOT EXISTS consulta.contacto_bot (
    id bigserial PRIMARY KEY,
    clientecuit text NOT NULL,
    telefono text NOT NULL CHECK (telefono ~ '^549[0-9]{10}$'),
    tipo text NOT NULL CHECK (tipo IN ('alta', 'baja')),
    tareas text[] NOT NULL DEFAULT '{ver_informes}'
        CHECK (cardinality(tareas) > 0 AND tareas <@ ARRAY['ver_informes', 'pedir_turnos']),
    pedido_por text NOT NULL CHECK (pedido_por ~ '^[0-9]{8,20}$'),
    -- alta: pendiente → aceptada | rechazada | vencida | anulada.  baja: hecha.
    estado text NOT NULL DEFAULT 'pendiente'
        CHECK (estado IN ('pendiente', 'aceptada', 'rechazada', 'vencida', 'anulada', 'hecha')),
    creada_en timestamptz NOT NULL DEFAULT now(),
    cerrada_en timestamptz,
    -- Cuándo lo llevó el publicador de contactos a la base de Suite (terceros.contacto_whatsapp).
    en_suite_en timestamptz,
    CHECK ((estado = 'pendiente') = (cerrada_en IS NULL)),
    CHECK (tipo = 'alta' OR estado = 'hecha')
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_contacto_bot_pendiente
    ON consulta.contacto_bot (clientecuit, telefono) WHERE estado = 'pendiente';
CREATE INDEX IF NOT EXISTS ix_contacto_bot_invitado
    ON consulta.contacto_bot (telefono) WHERE estado = 'pendiente';
CREATE INDEX IF NOT EXISTS ix_contacto_bot_para_suite
    ON consulta.contacto_bot (id) WHERE en_suite_en IS NULL AND estado <> 'pendiente';
CREATE INDEX IF NOT EXISTS ix_contacto_bot_aceptados
    ON consulta.contacto_bot (clientecuit, telefono) WHERE tipo = 'alta' AND estado = 'aceptada';

-- Una invitación vale 7 días.
CREATE OR REPLACE FUNCTION consulta._vencer_invitaciones() RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = consulta, pg_temp AS $$
    UPDATE consulta.contacto_bot SET estado = 'vencida', cerrada_en = now()
     WHERE estado = 'pendiente' AND creada_en < now() - interval '7 days';
$$;

CREATE OR REPLACE FUNCTION consulta._exigir_administrador(p_admin text, p_cuit text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = consulta, pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM consulta.telefono_productor
                    WHERE telefono = p_admin AND clientecuit = p_cuit AND activo
                      AND 'administrar_contactos' = ANY(tareas)) THEN
        RAISE EXCEPTION 'sin_permiso' USING ERRCODE = 'P0001';
    END IF;
END $$;

-- Los celulares del productor (activos) y las invitaciones sin contestar. Sólo para quien
-- administra los contactos de ese productor.
CREATE OR REPLACE FUNCTION consulta.bot_contactos(p_admin text, p_cuit text)
RETURNS TABLE (telefono text, tareas text[], estado text, agregado_por_bot boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = consulta, pg_temp AS $$
BEGIN
    PERFORM consulta._exigir_administrador(p_admin, p_cuit);
    PERFORM consulta._vencer_invitaciones();
    RETURN QUERY
        SELECT t.telefono, t.tareas, 'activo'::text,
               EXISTS (SELECT 1 FROM consulta.contacto_bot b
                        WHERE b.clientecuit = t.clientecuit AND b.telefono = t.telefono
                          AND b.tipo = 'alta' AND b.estado = 'aceptada')
          FROM consulta.telefono_productor t
         WHERE t.clientecuit = p_cuit AND t.activo
        UNION ALL
        SELECT b.telefono, b.tareas, 'invitado'::text, true
          FROM consulta.contacto_bot b
         WHERE b.clientecuit = p_cuit AND b.estado = 'pendiente'
        ORDER BY 3, 1;
END $$;

-- Invitar un celular. Devuelve la invitación (la misma si ya había una sin contestar) y el
-- nombre del productor para el mensaje al invitado. Motivos de rechazo (P0001): sin_permiso,
-- celular_invalido, es_el_mismo, ya_es_contacto, es_personal, tope_invitaciones.
CREATE OR REPLACE FUNCTION consulta.bot_invitar_contacto(p_admin text, p_cuit text, p_telefono text)
RETURNS TABLE (id bigint, productor text, nueva boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = consulta, pg_temp AS $$
DECLARE
    v_id bigint;
    v_productor text;
BEGIN
    PERFORM consulta._exigir_administrador(p_admin, p_cuit);
    IF p_telefono IS NULL OR p_telefono !~ '^549[0-9]{10}$' THEN
        RAISE EXCEPTION 'celular_invalido' USING ERRCODE = 'P0001';
    END IF;
    IF p_telefono = p_admin THEN
        RAISE EXCEPTION 'es_el_mismo' USING ERRCODE = 'P0001';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtext('contacto_bot:' || p_cuit));
    PERFORM consulta._vencer_invitaciones();
    IF EXISTS (SELECT 1 FROM consulta.telefono_productor t
                WHERE t.telefono = p_telefono AND t.clientecuit = p_cuit AND t.activo) THEN
        RAISE EXCEPTION 'ya_es_contacto' USING ERRCODE = 'P0001';
    END IF;
    IF EXISTS (SELECT 1 FROM consulta.telefono_personal tp WHERE tp.telefono = p_telefono AND tp.activo) THEN
        RAISE EXCEPTION 'es_personal' USING ERRCODE = 'P0001';
    END IF;
    SELECT btrim(p.razonsocial) INTO v_productor FROM fila.productor p WHERE p.clientecuit = p_cuit;
    SELECT b.id INTO v_id FROM consulta.contacto_bot b
     WHERE b.clientecuit = p_cuit AND b.telefono = p_telefono AND b.estado = 'pendiente';
    IF v_id IS NOT NULL THEN
        RETURN QUERY SELECT v_id, COALESCE(v_productor, 'El productor'), false;
        RETURN;
    END IF;
    IF (SELECT count(*) FROM consulta.contacto_bot b
         WHERE b.clientecuit = p_cuit AND b.tipo = 'alta' AND b.creada_en > now() - interval '1 day') >= 10 THEN
        RAISE EXCEPTION 'tope_invitaciones' USING ERRCODE = 'P0001';
    END IF;
    INSERT INTO consulta.contacto_bot (clientecuit, telefono, tipo, pedido_por)
    VALUES (p_cuit, p_telefono, 'alta', p_admin)
    RETURNING contacto_bot.id INTO v_id;
    RETURN QUERY SELECT v_id, COALESCE(v_productor, 'El productor'), true;
END $$;

-- Las invitaciones sin contestar de un celular (para preguntarle si acepta).
CREATE OR REPLACE FUNCTION consulta.bot_invitaciones(p_telefono text)
RETURNS TABLE (id bigint, clientecuit text, productor text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = consulta, pg_temp AS $$
BEGIN
    PERFORM consulta._vencer_invitaciones();
    RETURN QUERY
        SELECT b.id, b.clientecuit, COALESCE(btrim(p.razonsocial), 'un productor')
          FROM consulta.contacto_bot b LEFT JOIN fila.productor p ON p.clientecuit = b.clientecuit
         WHERE b.telefono = p_telefono AND b.estado = 'pendiente'
         ORDER BY b.creada_en, b.id;
END $$;

-- El invitado contesta. Sólo el mismo celular invitado puede aceptar (el mensaje llega de ese
-- número por WhatsApp: eso prueba que es suyo). Devuelve el estado final y quién lo invitó.
CREATE OR REPLACE FUNCTION consulta.bot_responder_invitacion(p_telefono text, p_id bigint, p_acepta boolean)
RETURNS TABLE (estado text, pedido_por text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = consulta, pg_temp AS $$
DECLARE
    v consulta.contacto_bot;
BEGIN
    PERFORM consulta._vencer_invitaciones();
    SELECT * INTO v FROM consulta.contacto_bot b WHERE b.id = p_id AND b.telefono = p_telefono FOR UPDATE;
    IF NOT FOUND OR v.estado <> 'pendiente' THEN
        RETURN QUERY SELECT COALESCE(v.estado, 'inexistente'), v.pedido_por;
        RETURN;
    END IF;
    IF p_acepta THEN
        -- Si la bodega ya lo dio de alta mientras tanto, se le suman las tareas de la invitación.
        INSERT INTO consulta.telefono_productor (telefono, clientecuit, activo, tareas)
        VALUES (v.telefono, v.clientecuit, true, v.tareas)
        ON CONFLICT (telefono, clientecuit) DO UPDATE SET
            activo = true,
            tareas = CASE WHEN consulta.telefono_productor.activo
                          THEN ARRAY(SELECT DISTINCT unnest(consulta.telefono_productor.tareas || EXCLUDED.tareas) ORDER BY 1)
                          ELSE EXCLUDED.tareas END;
    END IF;
    UPDATE consulta.contacto_bot SET estado = CASE WHEN p_acepta THEN 'aceptada' ELSE 'rechazada' END,
                                     cerrada_en = now()
     WHERE id = v.id;
    RETURN QUERY SELECT CASE WHEN p_acepta THEN 'aceptada' ELSE 'rechazada' END, v.pedido_por;
END $$;

-- Quitar un celular (o anular una invitación sin contestar). Nunca a quien administra los
-- contactos ni al mismo que lo pide: eso lo hace la bodega desde Gestión.
-- Devuelve 'quitado' o 'invitacion_anulada'. Motivos de rechazo: sin_permiso, es_el_mismo,
-- es_administrador, no_es_contacto.
CREATE OR REPLACE FUNCTION consulta.bot_quitar_contacto(p_admin text, p_cuit text, p_telefono text)
RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = consulta, pg_temp AS $$
DECLARE
    v_tareas text[];
BEGIN
    PERFORM consulta._exigir_administrador(p_admin, p_cuit);
    IF p_telefono = p_admin THEN
        RAISE EXCEPTION 'es_el_mismo' USING ERRCODE = 'P0001';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtext('contacto_bot:' || p_cuit));
    UPDATE consulta.contacto_bot SET estado = 'anulada', cerrada_en = now()
     WHERE clientecuit = p_cuit AND telefono = p_telefono AND estado = 'pendiente';
    IF FOUND THEN
        RETURN 'invitacion_anulada';
    END IF;
    SELECT t.tareas INTO v_tareas FROM consulta.telefono_productor t
     WHERE t.telefono = p_telefono AND t.clientecuit = p_cuit AND t.activo FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no_es_contacto' USING ERRCODE = 'P0001';
    END IF;
    IF 'administrar_contactos' = ANY(v_tareas) THEN
        RAISE EXCEPTION 'es_administrador' USING ERRCODE = 'P0001';
    END IF;
    UPDATE consulta.telefono_productor SET activo = false
     WHERE telefono = p_telefono AND clientecuit = p_cuit;
    INSERT INTO consulta.contacto_bot (clientecuit, telefono, tipo, tareas, pedido_por, estado, cerrada_en)
    VALUES (p_cuit, p_telefono, 'baja',
            CASE WHEN cardinality(array_remove(v_tareas, 'administrar_contactos')) > 0
                 THEN array_remove(v_tareas, 'administrar_contactos') ELSE '{ver_informes}' END,
            p_admin, 'hecha', now());
    RETURN 'quitado';
END $$;


-- ==========================================================================================
-- C2 + D2. Avisos de la cola del bot
-- ==========================================================================================

-- El aviso de «pasá a báscula» sabe de qué camión es (para no mandarlo tarde ni de un camión
-- que ya no está llamado).
ALTER TABLE fila.aviso_productor ADD COLUMN IF NOT EXISTS viaje_id bigint REFERENCES fila.viaje(id);
CREATE INDEX IF NOT EXISTS ix_aviso_viaje ON fila.aviso_productor (viaje_id, creado_en) WHERE viaje_id IS NOT NULL;

-- Igual que en 043 y, además, los contactos que el productor sumó desde el bot (C2): también
-- reciben el aviso de los días asignados o postergados.
CREATE OR REPLACE FUNCTION fila._encolar_aviso(p_oferta fila.oferta, p_texto text)
RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v_n integer;
    v_productor text;
    v_bodega text := initcap(replace(p_oferta.sede, '-', ' '));
    v_plantilla text;
    v_parametros jsonb;
    v_desde date;
    v_hasta date;
    v_camiones bigint;
BEGIN
    IF p_texto IS NULL OR btrim(p_texto) = '' THEN
        RETURN 0;
    END IF;
    SELECT btrim(razonsocial) INTO v_productor FROM fila.productor WHERE clientecuit = p_oferta.clientecuit;
    IF p_oferta.estado = 'asignada' THEN
        SELECT min(fecha), max(fecha), sum(camiones) INTO v_desde, v_hasta, v_camiones
          FROM fila.turno
         WHERE oferta_id = p_oferta.id AND estado = 'activo' AND creado_en = now();
        IF v_desde IS NOT NULL THEN
            v_plantilla := 'turnos_asignados';
            v_parametros := jsonb_build_array(
                v_productor, v_bodega, p_oferta.variedad, fila._dia_largo(v_desde), fila._dia_largo(v_hasta),
                v_camiones || CASE WHEN v_camiones = 1 THEN ' camión' ELSE ' camiones' END);
        END IF;
    ELSIF p_oferta.estado = 'detenida' AND p_oferta.detenida_hasta IS NOT NULL THEN
        v_plantilla := 'oferta_postergada';
        v_parametros := jsonb_build_array(
            v_productor, v_bodega, p_oferta.variedad, fila._dia_largo(p_oferta.detenida_hasta));
    END IF;
    IF v_productor IS NULL THEN
        v_plantilla := NULL;
        v_parametros := NULL;
    END IF;
    WITH habilitados AS (
        SELECT tp.telefono FROM consulta.telefono_productor tp
         WHERE tp.clientecuit = p_oferta.clientecuit AND tp.activo
           AND 'pedir_turnos' = ANY(tp.tareas) AND tp.telefono ~ '^[0-9]{8,20}$'
    ), destino AS (
        SELECT telefono FROM habilitados WHERE telefono = p_oferta.telefono
        UNION
        SELECT telefono FROM habilitados
         WHERE NOT EXISTS (SELECT 1 FROM habilitados h WHERE h.telefono = p_oferta.telefono)
        UNION
        SELECT tp.telefono FROM consulta.telefono_productor tp
         WHERE tp.clientecuit = p_oferta.clientecuit AND tp.activo AND tp.telefono ~ '^[0-9]{8,20}$'
           AND EXISTS (SELECT 1 FROM consulta.contacto_bot b
                        WHERE b.clientecuit = tp.clientecuit AND b.telefono = tp.telefono
                          AND b.tipo = 'alta' AND b.estado = 'aceptada')
    )
    INSERT INTO fila.aviso_productor (oferta_id, telefono, texto, plantilla, parametros)
    SELECT p_oferta.id, telefono, left(p_texto, 3000), v_plantilla, v_parametros FROM destino;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    RETURN v_n;
END $$;

-- Igual que en 043; el tope de 60 por hora cuenta sólo los avisos internos de mosto (los de
-- «pasá a báscula» también van sin oferta y no tienen que frenarlos).
CREATE OR REPLACE FUNCTION fila.encolar_aviso_mosto(
    p_telefono text, p_patente text, p_proveedor text, p_compra integer, p_horas numeric, p_bodega text
) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v_id bigint;
BEGIN
    IF p_telefono IS NULL OR NOT EXISTS (
        SELECT 1 FROM consulta.telefono_personal tp WHERE tp.telefono = p_telefono AND tp.activo
    ) THEN
        RAISE EXCEPTION 'ese celular no está activo en Personal en el bot' USING ERRCODE = 'P0001';
    END IF;
    IF p_patente IS NULL OR p_patente !~ '^[A-Z0-9]{5,10}$'
       OR p_bodega IS NULL OR p_bodega !~ '^[A-Za-zÁÉÍÓÚáéíóúñÑ ]{2,30}$'
       OR p_proveedor IS NULL OR length(btrim(p_proveedor)) NOT BETWEEN 1 AND 120
       OR p_compra IS NULL OR p_compra < 1 OR p_horas IS NULL OR p_horas < 0 OR p_horas > 10000 THEN
        RAISE EXCEPTION 'datos del aviso inválidos' USING ERRCODE = 'P0001';
    END IF;
    IF (SELECT count(*) FROM fila.aviso_productor
         WHERE oferta_id IS NULL AND viaje_id IS NULL AND creado_en > now() - interval '1 hour') >= 60 THEN
        RAISE EXCEPTION 'tope de avisos internos por hora' USING ERRCODE = 'P0001';
    END IF;
    INSERT INTO fila.aviso_productor (oferta_id, telefono, texto, plantilla, parametros)
    VALUES (NULL, p_telefono, format(
        'URGENTE mosto virgen: el camión %s (%s, compra N.º %s) lleva %s h en %s sin descargarse. '
        'Hay que descargarlo o pasarlo al concentrador.',
        p_patente, btrim(p_proveedor), p_compra, round(p_horas, 1), p_bodega),
        'mosto_virgen_demorado',
        jsonb_build_array(p_patente, btrim(p_proveedor), p_compra::text, round(p_horas, 1)::text, p_bodega))
    RETURNING id INTO v_id;
    RETURN v_id;
END $$;

-- D2. Al pasar un camión a «llamado» (consola de la guardia o Gestión), aviso al chofer.
-- Nunca frena el llamado: si algo falla, el camión queda llamado igual y no sale el aviso.
CREATE OR REPLACE FUNCTION fila._avisar_camion_llamado() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v_telefono text;
    v_bodega text;
BEGIN
    BEGIN
        v_telefono := consulta.celular_whatsapp(NEW.chofer_tel);
        IF v_telefono IS NULL THEN
            RETURN NULL;
        END IF;
        -- Un doble toque (o «no vino» y volver a llamar enseguida) no repite el mensaje.
        IF EXISTS (SELECT 1 FROM fila.aviso_productor a
                    WHERE a.viaje_id = NEW.id AND a.creado_en > now() - interval '2 minutes') THEN
            RETURN NULL;
        END IF;
        v_bodega := initcap(replace(NEW.sede, '-', ' '));
        INSERT INTO fila.aviso_productor (oferta_id, viaje_id, telefono, texto, plantilla, parametros)
        VALUES (NULL, NEW.id, v_telefono,
                format('Pasá a báscula: el camión %s ya puede entrar en %s. Acercate al portón.',
                       NEW.patente, v_bodega),
                'camion_llamado', jsonb_build_array(NEW.patente, v_bodega));
    EXCEPTION WHEN OTHERS THEN
        RAISE WARNING 'no se pudo encolar el aviso del camión % llamado: %', NEW.id, SQLERRM;
    END;
    RETURN NULL;
END $$;

DROP TRIGGER IF EXISTS tg_avisar_camion_llamado ON fila.viaje;
CREATE TRIGGER tg_avisar_camion_llamado AFTER UPDATE OF estado ON fila.viaje
    FOR EACH ROW WHEN (NEW.estado = 'llamado' AND OLD.estado IS DISTINCT FROM 'llamado')
    EXECUTE FUNCTION fila._avisar_camion_llamado();

-- Igual que en 043; el aviso de un camión llamado sólo sale mientras sirve: en los primeros
-- 20 minutos y si el camión sigue llamado. Los que ya no sirven quedan marcados sin enviar.
CREATE OR REPLACE FUNCTION fila.tomar_avisos(p_lote integer)
RETURNS TABLE (id bigint, telefono text, texto text, plantilla text, parametros jsonb)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
BEGIN
    UPDATE fila.aviso_productor a
       SET intentos = 5, ultimo_error = 'no salió a tiempo: el camión ya no estaba llamado'
     WHERE a.enviado_en IS NULL AND a.intentos < 5 AND a.viaje_id IS NOT NULL
       AND (a.creado_en < now() - interval '20 minutes'
            OR NOT EXISTS (SELECT 1 FROM fila.viaje v WHERE v.id = a.viaje_id AND v.estado = 'llamado'));
    RETURN QUERY
    WITH tomados AS (
        UPDATE fila.aviso_productor a
           SET tomado_en = now(), intentos = a.intentos + 1
         WHERE a.id IN (
            SELECT x.id FROM fila.aviso_productor x
             WHERE x.enviado_en IS NULL AND x.intentos < 5
               AND (x.tomado_en IS NULL OR x.tomado_en < now() - interval '10 minutes')
             ORDER BY x.creado_en LIMIT LEAST(GREATEST(p_lote, 1), 50)
             FOR UPDATE SKIP LOCKED)
        RETURNING a.id, a.telefono, a.texto, a.plantilla, a.parametros)
    SELECT t.id, t.telefono, t.texto, t.plantilla, t.parametros FROM tomados t;
END $$;


-- ==========================================================================================
-- G1. Comprobante DDJJ automático
-- ==========================================================================================

-- Uno por descarga (sede + CIU) y celular: la clave impide mandarlo dos veces.
CREATE TABLE IF NOT EXISTS consulta.comprobante_automatico (
    sede text NOT NULL,
    ciu text NOT NULL,
    telefono text NOT NULL CHECK (telefono ~ '^[0-9]{8,20}$'),
    clientecuit text NOT NULL,
    creado_en timestamptz NOT NULL DEFAULT now(),
    tomado_en timestamptz,
    intentos integer NOT NULL DEFAULT 0,
    enviado_en timestamptz,
    wamid text,
    ultimo_error text,
    PRIMARY KEY (sede, ciu, telefono)
);
CREATE INDEX IF NOT EXISTS ix_comprobante_automatico_pendiente
    ON consulta.comprobante_automatico (creado_en) WHERE enviado_en IS NULL;

-- Una descarga queda «descargado» (la publica Recepción desde Oracle): se anota el comprobante
-- para cada celular del productor con «ver informes». Sólo las de los últimos 2 días: volver a
-- publicar descargas viejas (infra/045) no manda nada. Nunca frena la publicación.
CREATE OR REPLACE FUNCTION consulta._anotar_comprobante_automatico() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = consulta, pg_temp AS $$
BEGIN
    IF NEW.estado <> 'descargado' OR NEW.clientecuit IS NULL OR NEW.ciu IS NULL OR NEW.fecha IS NULL
       OR COALESCE(NEW.neto, 0) <= 0
       OR NEW.fecha < (now() AT TIME ZONE 'America/Argentina/San_Juan') - interval '2 days' THEN
        RETURN NULL;
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.estado = 'descargado' AND COALESCE(OLD.neto, 0) > 0 THEN
        RETURN NULL;
    END IF;
    BEGIN
        INSERT INTO consulta.comprobante_automatico (sede, ciu, telefono, clientecuit)
        SELECT NEW.sede, NEW.ciu, t.telefono, NEW.clientecuit
          FROM consulta.telefono_productor t
         WHERE t.clientecuit = NEW.clientecuit AND t.activo AND 'ver_informes' = ANY(t.tareas)
        ON CONFLICT DO NOTHING;
    EXCEPTION WHEN OTHERS THEN
        RAISE WARNING 'no se pudo anotar el comprobante automático de %/%: %', NEW.sede, NEW.ciu, SQLERRM;
    END;
    RETURN NULL;
END $$;

DROP TRIGGER IF EXISTS tg_comprobante_automatico ON consulta.descarga_publica;
CREATE TRIGGER tg_comprobante_automatico AFTER INSERT OR UPDATE OF estado, neto ON consulta.descarga_publica
    FOR EACH ROW EXECUTE FUNCTION consulta._anotar_comprobante_automatico();

-- El worker del bot toma los comprobantes para mandar, con los datos para armar el PDF. Espera
-- el azúcar hasta 2 horas (llega después del peso); pasado ese tiempo sale sin azúcar. No manda
-- los de más de 2 días ni a un celular que ya no tiene «ver informes». Reserva 10 minutos.
CREATE OR REPLACE FUNCTION consulta.tomar_comprobantes(p_lote integer)
RETURNS TABLE (sede text, ciu text, telefono text, clientecuit text, codigo text, titular text,
               fecha timestamp, neto bigint, variedad text, azucar numeric)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = consulta, pg_temp AS $$
BEGIN
    UPDATE consulta.comprobante_automatico c
       SET intentos = 5, ultimo_error = 'no salió a tiempo o el celular ya no tiene permiso'
     WHERE c.enviado_en IS NULL AND c.intentos < 5
       AND (c.creado_en < now() - interval '2 days'
            OR NOT EXISTS (SELECT 1 FROM consulta.telefono_productor t
                            WHERE t.telefono = c.telefono AND t.clientecuit = c.clientecuit AND t.activo
                              AND 'ver_informes' = ANY(t.tareas)));
    RETURN QUERY
    WITH elegidos AS (
        SELECT c.sede, c.ciu, c.telefono
          FROM consulta.comprobante_automatico c
         WHERE c.enviado_en IS NULL AND c.intentos < 5
           AND (c.tomado_en IS NULL OR c.tomado_en < now() - interval '10 minutes')
           AND EXISTS (SELECT 1 FROM consulta.descarga_publica d
                        WHERE d.sede = c.sede AND d.ciu = c.ciu AND d.estado = 'descargado'
                          AND (d.azucar IS NOT NULL OR c.creado_en < now() - interval '2 hours'))
         ORDER BY c.creado_en LIMIT LEAST(GREATEST(p_lote, 1), 20)
         FOR UPDATE SKIP LOCKED
    ), tomados AS (
        UPDATE consulta.comprobante_automatico c
           SET tomado_en = now(), intentos = c.intentos + 1
          FROM elegidos e
         WHERE c.sede = e.sede AND c.ciu = e.ciu AND c.telefono = e.telefono
        RETURNING c.sede, c.ciu, c.telefono, c.clientecuit
    )
    SELECT t.sede, t.ciu, t.telefono, t.clientecuit,
           COALESCE(d.clientecodigo, p.codigos[1], t.clientecuit),
           COALESCE(btrim(p.razonsocial), ''),
           d.fecha, d.neto, d.variedad, d.azucar
      FROM tomados t
      LEFT JOIN fila.productor p ON p.clientecuit = t.clientecuit
      LEFT JOIN LATERAL (
          SELECT x.clientecodigo, x.fecha, x.neto, x.variedad, x.azucar
            FROM consulta.descarga_publica x
           WHERE x.sede = t.sede AND x.ciu = t.ciu AND x.estado = 'descargado'
           ORDER BY x.actualizado_en DESC LIMIT 1) d ON true;
END $$;

CREATE OR REPLACE FUNCTION consulta.marcar_comprobante(
    p_sede text, p_ciu text, p_telefono text, p_wamid text, p_error text, p_nota text
) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = consulta, pg_temp AS $$
    UPDATE consulta.comprobante_automatico
       SET enviado_en = CASE WHEN p_error IS NULL THEN now() END,
           wamid = left(p_wamid, 200), ultimo_error = left(COALESCE(p_error, p_nota), 300)
     WHERE sede = p_sede AND ciu = p_ciu AND telefono = p_telefono AND enviado_en IS NULL;
$$;


-- ==========================================================================================
-- Permisos
-- ==========================================================================================

REVOKE ALL ON FUNCTION consulta._vencer_invitaciones(), consulta._exigir_administrador(text, text),
    consulta.bot_contactos(text, text), consulta.bot_invitar_contacto(text, text, text),
    consulta.bot_invitaciones(text), consulta.bot_responder_invitacion(text, bigint, boolean),
    consulta.bot_quitar_contacto(text, text, text), fila._avisar_camion_llamado(),
    consulta._anotar_comprobante_automatico(), consulta.tomar_comprobantes(integer),
    consulta.marcar_comprobante(text, text, text, text, text, text)
    FROM PUBLIC;

GRANT EXECUTE ON FUNCTION consulta.bot_contactos(text, text), consulta.bot_invitar_contacto(text, text, text),
    consulta.bot_invitaciones(text), consulta.bot_responder_invitacion(text, bigint, boolean),
    consulta.bot_quitar_contacto(text, text, text), consulta.tomar_comprobantes(integer),
    consulta.marcar_comprobante(text, text, text, text, text, text)
    TO consulta_bot;

-- El publicador de contactos (Suite) lee lo que se hizo por el bot y marca lo que ya llevó.
GRANT SELECT ON consulta.contacto_bot TO consulta_publicador;
GRANT UPDATE (en_suite_en) ON consulta.contacto_bot TO consulta_publicador;

-- Gestión (tablero de ofertas) ve los avisos como hasta ahora; la columna nueva no hace falta.

COMMIT;
