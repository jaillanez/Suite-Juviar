-- DMZ: Fase 2 de la fila de camiones.
--
--   E2  Cierre de la cosecha orgánica de una bodega. Ya no se cierra sólo la sesión del día: la
--       bodega (Gestión), Báscula o la guardia (si los parámetros los dejan abrir la sesión)
--       cierran la cosecha orgánica de la temporada. Los turnos orgánicos que quedan y las
--       ofertas orgánicas sin terminar pasan a convencional, queda todo en fila.evento y se avisa
--       a cada productor. La bodega la puede reabrir desde Gestión (vuelve a orgánico lo que se
--       pasó, si el certificado sigue vigente). Con la cosecha cerrada, una oferta o un turno
--       orgánico nuevo de esa bodega se toma como convencional y la sesión orgánica no se abre.
--   F1  Día de lluvia. Gestión calcula a qué día pasa cada turno del día de lluvia (sin pasarse
--       de la capacidad de cada día, sin domingos, con la estrategia de la bodega en
--       fila.parametro_lluvia) y la base comprueba el reparto antes de guardarlo. Se puede
--       deshacer la última reprogramación de una bodega mientras no haya llegado ningún camión
--       de los turnos movidos.
--   F2  Aviso con «Confirmo» / «No puedo». Cada productor afectado por la lluvia o por el cierre
--       de la orgánica recibe un WhatsApp (plantilla con botones de respuesta rápida) y el bot
--       anota lo que contesta en fila.confirmacion. Los que no pueden (y los turnos que no
--       entraron en ningún día) quedan en Gestión para que la bodega los reasigne.
--
-- Las plantillas nuevas (turno_reprogramado_lluvia, turno_suspendido_lluvia,
-- reprogramacion_anulada, cosecha_organica_cerrada) están en
-- apps/consulta/src/consulta_publica/bot/plantillas.py; hasta que Meta las apruebe, el aviso sale
-- como texto (llega si la persona escribió en las últimas 24 h).
--
-- Sólo la DMZ: los permisos de Gestión viven en el código. Se aplica con el rol administrador
-- ANTES de instalar la versión nueva (el código anterior sigue andando con esto aplicado).
-- Transaccional e idempotente.

BEGIN;

-- ==========================================================================================
-- Tablas
-- ==========================================================================================

-- Parámetros del día de lluvia, por bodega. Sin fila: «repartir» en hasta 6 días hábiles.
CREATE TABLE IF NOT EXISTS fila.parametro_lluvia (
    sede text PRIMARY KEY CHECK (sede ~ '^[a-z0-9_-]{2,30}$'),
    -- repartir: cada turno al primer día con cupo, en el orden de prioridad (orgánica primero).
    -- siguiente_dia: todos juntos al primer día hábil que tenga cupo para todos; lo que no entra
    -- sigue al día siguiente, sin volver atrás.
    estrategia text NOT NULL DEFAULT 'repartir' CHECK (estrategia IN ('repartir', 'siguiente_dia')),
    dias_maximos integer NOT NULL DEFAULT 6 CHECK (dias_maximos BETWEEN 1 AND 30),  -- días hábiles
    actualizado_por text NOT NULL,
    actualizado_en timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS fila.cierre_organica (
    id bigserial PRIMARY KEY,
    sede text NOT NULL CHECK (sede ~ '^[a-z0-9_-]{2,30}$'),
    temporada integer NOT NULL,
    cerrada_en timestamptz NOT NULL DEFAULT now(),
    cerrada_por text NOT NULL,
    cerrada_desde text NOT NULL CHECK (cerrada_desde IN ('guardia', 'bascula', 'bodega')),
    turnos bigint[] NOT NULL DEFAULT '{}',   -- los que pasaron a convencional (para reabrir)
    ofertas bigint[] NOT NULL DEFAULT '{}',
    reabierta_en timestamptz,
    reabierta_por text,
    CHECK ((reabierta_en IS NULL) = (reabierta_por IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_cierre_organica_vigente ON fila.cierre_organica (sede) WHERE reabierta_en IS NULL;

CREATE TABLE IF NOT EXISTS fila.reprogramacion (
    id bigserial PRIMARY KEY,
    sede text NOT NULL CHECK (sede ~ '^[a-z0-9_-]{2,30}$'),
    fecha date NOT NULL,                     -- el día de lluvia
    estrategia text NOT NULL,
    dias_maximos integer NOT NULL,
    creada_por text NOT NULL,
    creada_en timestamptz NOT NULL DEFAULT now(),
    deshecha_por text,
    deshecha_en timestamptz,
    CHECK ((deshecha_en IS NULL) = (deshecha_por IS NULL))
);
CREATE INDEX IF NOT EXISTS ix_reprogramacion_sede ON fila.reprogramacion (sede, id DESC);

CREATE TABLE IF NOT EXISTS fila.reprogramacion_turno (
    reprogramacion_id bigint NOT NULL REFERENCES fila.reprogramacion(id),
    turno_id bigint NOT NULL REFERENCES fila.turno(id),
    orden integer NOT NULL,
    fecha_original date NOT NULL,
    fecha_nueva date,                        -- NULL: no entró en ningún día y se suspendió
    PRIMARY KEY (reprogramacion_id, turno_id)
);

-- Lo que se le pide confirmar a un productor (una por productor y por cambio).
CREATE TABLE IF NOT EXISTS fila.confirmacion (
    id bigserial PRIMARY KEY,
    sede text NOT NULL,
    clientecuit text NOT NULL,
    motivo text NOT NULL CHECK (motivo IN ('lluvia', 'cierre_organica')),
    reprogramacion_id bigint REFERENCES fila.reprogramacion(id),
    cierre_id bigint REFERENCES fila.cierre_organica(id),
    turnos bigint[] NOT NULL DEFAULT '{}',
    detalle text NOT NULL CHECK (char_length(detalle) BETWEEN 1 AND 500),
    -- pendiente → confirmado | no_puede (lo contesta el productor). sin_lugar: el turno no entró
    -- en ningún día. anulada: se deshizo la lluvia o se reabrió la orgánica.
    estado text NOT NULL DEFAULT 'pendiente'
        CHECK (estado IN ('pendiente', 'confirmado', 'no_puede', 'sin_lugar', 'anulada')),
    respondido_por text,
    respondido_en timestamptz,
    resuelta_por text,                       -- la bodega ya lo reasignó
    resuelta_en timestamptz,
    creado_en timestamptz NOT NULL DEFAULT now(),
    CHECK ((reprogramacion_id IS NULL) <> (cierre_id IS NULL)),
    CHECK ((resuelta_en IS NULL) = (resuelta_por IS NULL))
);
CREATE INDEX IF NOT EXISTS ix_confirmacion_sede ON fila.confirmacion (sede, estado, creado_en);
CREATE INDEX IF NOT EXISTS ix_confirmacion_cuit ON fila.confirmacion (clientecuit, estado);

ALTER TABLE fila.turno ADD COLUMN IF NOT EXISTS confirmacion_id bigint REFERENCES fila.confirmacion(id);
ALTER TABLE fila.aviso_productor ADD COLUMN IF NOT EXISTS confirmacion_id bigint REFERENCES fila.confirmacion(id);
CREATE INDEX IF NOT EXISTS ix_aviso_confirmacion ON fila.aviso_productor (confirmacion_id)
    WHERE confirmacion_id IS NOT NULL;

-- La sesión abierta también se cierra al cerrar la cosecha orgánica.
ALTER TABLE fila.sesion_organica DROP CONSTRAINT IF EXISTS sesion_organica_cerrada_desde_check;
ALTER TABLE fila.sesion_organica ADD CONSTRAINT sesion_organica_cerrada_desde_check
    CHECK (cerrada_desde IN ('guardia', 'bascula', 'parametro', 'cierre_cosecha'));


-- ==========================================================================================
-- Ayudas
-- ==========================================================================================

CREATE OR REPLACE FUNCTION fila._hoy() RETURNS date
LANGUAGE sql STABLE SET search_path = fila, pg_temp AS $$
    SELECT (now() AT TIME ZONE 'America/Argentina/San_Juan')::date;
$$;

CREATE OR REPLACE FUNCTION fila._nombre_bodega(p_sede text) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path = fila, pg_temp AS $$
    SELECT CASE p_sede WHEN 'media-agua' THEN 'Media Agua' ELSE initcap(replace(p_sede, '-', ' ')) END;
$$;

-- «martes 03/03», «martes 03/03 y miércoles 04/03», «martes 03/03, miércoles 04/03 y jueves 05/03».
CREATE OR REPLACE FUNCTION fila._dias_en_palabras(p_dias date[]) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path = fila, pg_temp AS $$
    WITH d AS (SELECT DISTINCT x FROM unnest(p_dias) x WHERE x IS NOT NULL),
    o AS (SELECT fila._dia_largo(x) AS t, row_number() OVER (ORDER BY x) AS n, count(*) OVER () AS total FROM d)
    SELECT CASE WHEN max(total) = 1 THEN max(t)
                ELSE string_agg(t, ', ' ORDER BY n) FILTER (WHERE n < total) || ' y ' || max(t) FILTER (WHERE n = total)
           END
      FROM o;
$$;

CREATE OR REPLACE FUNCTION fila.cosecha_organica_cerrada(p_sede text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    SELECT EXISTS (SELECT 1 FROM fila.cierre_organica WHERE sede = p_sede AND reabierta_en IS NULL);
$$;

-- Avisa a cada celular activo del productor que pide turnos o ve informes.
CREATE OR REPLACE FUNCTION fila._avisar_confirmacion(
    p_conf fila.confirmacion, p_plantilla text, p_parametros jsonb, p_texto text
) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v_n integer;
BEGIN
    INSERT INTO fila.aviso_productor (telefono, texto, plantilla, parametros, confirmacion_id)
    SELECT DISTINCT tp.telefono, left(p_texto, 3000), p_plantilla, p_parametros, p_conf.id
      FROM consulta.telefono_productor tp
     WHERE tp.clientecuit = p_conf.clientecuit AND tp.activo AND tp.telefono ~ '^[0-9]{8,20}$'
       AND tp.tareas && ARRAY['pedir_turnos', 'ver_informes'];
    GET DIAGNOSTICS v_n = ROW_COUNT;
    RETURN v_n;
END $$;

-- Un aviso que todavía no salió y ya no sirve queda marcado y no se manda.
CREATE OR REPLACE FUNCTION fila._anular_avisos(p_confirmaciones bigint[], p_motivo text) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v_n integer;
BEGIN
    UPDATE fila.aviso_productor SET intentos = 5, ultimo_error = left(p_motivo, 300)
     WHERE confirmacion_id = ANY(p_confirmaciones) AND enviado_en IS NULL AND intentos < 5;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    RETURN v_n;
END $$;


-- ==========================================================================================
-- E2. Cierre de la cosecha orgánica
-- ==========================================================================================

-- Con la cosecha orgánica cerrada, lo nuevo de esa bodega entra como convencional (el bot,
-- Gestión y la fila pasan por acá; reabrir primero levanta el cierre y después restaura).
CREATE OR REPLACE FUNCTION fila._organica_cerrada_a_convencional() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
BEGIN
    IF TG_TABLE_NAME = 'oferta' THEN
        IF NEW.organica AND fila.cosecha_organica_cerrada(NEW.sede) THEN
            NEW.organica := false;
        END IF;
    ELSIF NEW.declara_organica AND fila.cosecha_organica_cerrada(NEW.sede) THEN
        NEW.declara_organica := false;
    END IF;
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS tg_oferta_organica_cerrada ON fila.oferta;
CREATE TRIGGER tg_oferta_organica_cerrada BEFORE INSERT OR UPDATE OF organica ON fila.oferta
    FOR EACH ROW WHEN (NEW.organica) EXECUTE FUNCTION fila._organica_cerrada_a_convencional();
DROP TRIGGER IF EXISTS tg_turno_organica_cerrada ON fila.turno;
CREATE TRIGGER tg_turno_organica_cerrada BEFORE INSERT OR UPDATE OF declara_organica ON fila.turno
    FOR EACH ROW WHEN (NEW.declara_organica) EXECUTE FUNCTION fila._organica_cerrada_a_convencional();

-- Igual que en 039, y además: con la cosecha orgánica cerrada la bodega no recibe orgánica
-- (no hay sesión ni prioridad) y lo dice cosecha_cerrada. Cambia lo que devuelve: se recrea.
DROP FUNCTION IF EXISTS fila.estado_organica(text, timestamptz);
CREATE FUNCTION fila.estado_organica(p_sede text, p_momento timestamptz DEFAULT now())
RETURNS TABLE(recibe boolean, abierta boolean, origen text, desde timestamptz, hasta timestamptz,
              abierta_por text, abierta_desde text, prioridad boolean, quien_abre text,
              modo_franjas text, inicio_cosecha date, dias_prioridad integer,
              cosecha_cerrada boolean, cosecha_cerrada_en timestamptz)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v_par fila.parametro_organica;
    v_local timestamp := p_momento AT TIME ZONE 'America/Argentina/San_Juan';
    v_ses fila.sesion_organica;
    v_franja fila.franja_organica;
    v_cierre fila.cierre_organica;
BEGIN
    SELECT * INTO v_par FROM fila.parametro_organica WHERE sede = p_sede;
    SELECT * INTO v_cierre FROM fila.cierre_organica c WHERE c.sede = p_sede AND c.reabierta_en IS NULL;
    IF v_par.sede IS NULL OR NOT v_par.recibe_organica OR v_cierre.id IS NOT NULL THEN
        RETURN QUERY SELECT false, false, NULL::text, NULL::timestamptz, NULL::timestamptz,
            NULL::text, NULL::text, false, COALESCE(v_par.quien_abre, 'ambos'),
            COALESCE(v_par.modo_franjas, 'manual'), v_par.inicio_cosecha,
            COALESCE(v_par.dias_prioridad, 15),
            v_cierre.id IS NOT NULL, v_cierre.cerrada_en;
        RETURN;
    END IF;
    prioridad := v_par.inicio_cosecha IS NOT NULL
        AND v_local::date >= v_par.inicio_cosecha
        AND v_local::date < v_par.inicio_cosecha + v_par.dias_prioridad;
    IF v_par.modo_franjas = 'fijas' THEN
        SELECT * INTO v_franja FROM fila.franja_organica f
         WHERE f.sede = p_sede AND f.dia_semana = extract(isodow FROM v_local)
           AND v_local::time >= f.desde AND v_local::time < f.hasta
         ORDER BY f.desde LIMIT 1;
        RETURN QUERY SELECT true, FOUND, CASE WHEN FOUND THEN 'franja' END,
            CASE WHEN FOUND THEN (v_local::date + v_franja.desde) AT TIME ZONE 'America/Argentina/San_Juan' END,
            CASE WHEN FOUND THEN (v_local::date + v_franja.hasta) AT TIME ZONE 'America/Argentina/San_Juan' END,
            NULL::text, NULL::text, prioridad, v_par.quien_abre, v_par.modo_franjas,
            v_par.inicio_cosecha, v_par.dias_prioridad, false, NULL::timestamptz;
        RETURN;
    END IF;
    SELECT * INTO v_ses FROM fila.sesion_organica s
     WHERE s.sede = p_sede AND s.cerrada_en IS NULL;
    RETURN QUERY SELECT true, FOUND, CASE WHEN FOUND THEN 'manual' END,
        v_ses.abierta_en, NULL::timestamptz, v_ses.abierta_por, v_ses.abierta_desde,
        prioridad, v_par.quien_abre, v_par.modo_franjas, v_par.inicio_cosecha, v_par.dias_prioridad,
        false, NULL::timestamptz;
END $$;

-- Igual que en 039; además no se abre ni se cierra la sesión con la cosecha orgánica cerrada.
CREATE OR REPLACE FUNCTION fila._puede_operar_sesion(p_sede text, p_desde text)
RETURNS fila.parametro_organica LANGUAGE plpgsql SET search_path = fila, pg_temp AS $$
DECLARE v_par fila.parametro_organica;
BEGIN
    SELECT * INTO v_par FROM fila.parametro_organica WHERE sede = p_sede FOR UPDATE;
    IF NOT FOUND OR NOT v_par.recibe_organica THEN
        RAISE EXCEPTION 'esta bodega no recibe uva orgánica' USING ERRCODE = 'P0001';
    END IF;
    IF fila.cosecha_organica_cerrada(p_sede) THEN
        RAISE EXCEPTION 'la cosecha orgánica de esta bodega está cerrada' USING ERRCODE = 'P0001';
    END IF;
    IF v_par.modo_franjas <> 'manual' THEN
        RAISE EXCEPTION 'la sesión orgánica sigue las franjas horarias fijas' USING ERRCODE = 'P0001';
    END IF;
    IF v_par.quien_abre <> 'ambos' AND v_par.quien_abre <> p_desde THEN
        RAISE EXCEPTION 'la sesión orgánica la abre y la cierra %',
            CASE v_par.quien_abre WHEN 'guardia' THEN 'la guardia' ELSE 'la báscula' END
            USING ERRCODE = 'P0001';
    END IF;
    RETURN v_par;
END $$;

-- p_desde: 'bodega' (Gestión, perfil Bodega) siempre puede; 'guardia' y 'bascula' sólo si los
-- parámetros los dejan abrir y cerrar la sesión orgánica.
CREATE OR REPLACE FUNCTION fila.cerrar_cosecha_organica(p_sede text, p_actor text, p_desde text)
RETURNS fila.cierre_organica
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v_hoy date := fila._hoy();
    v_actor text := left(btrim(p_actor), 100);
    v_par fila.parametro_organica;
    v_cierre fila.cierre_organica;
    v_conf fila.confirmacion;
    v_turnos bigint[];
    v_ofertas bigint[];
    v_cuit text;
    v_productor text;
    v_bodega text := fila._nombre_bodega(p_sede);
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' OR p_desde IS NULL OR p_desde NOT IN ('guardia', 'bascula', 'bodega') THEN
        RAISE EXCEPTION 'falta quién cierra la cosecha orgánica' USING ERRCODE = 'P0001';
    END IF;
    SELECT * INTO v_par FROM fila.parametro_organica WHERE sede = p_sede FOR UPDATE;
    IF NOT FOUND OR NOT v_par.recibe_organica THEN
        RAISE EXCEPTION 'esta bodega no recibe uva orgánica' USING ERRCODE = 'P0001';
    END IF;
    IF p_desde <> 'bodega' AND v_par.quien_abre <> 'ambos' AND v_par.quien_abre <> p_desde THEN
        RAISE EXCEPTION 'la cosecha orgánica la cierra la bodega o %',
            CASE v_par.quien_abre WHEN 'guardia' THEN 'la guardia' ELSE 'la báscula' END
            USING ERRCODE = 'P0001';
    END IF;
    IF fila.cosecha_organica_cerrada(p_sede) THEN
        RAISE EXCEPTION 'la cosecha orgánica de esta bodega ya está cerrada' USING ERRCODE = 'P0001';
    END IF;

    UPDATE fila.sesion_organica
       SET cerrada_en = now(), cerrada_por = v_actor, cerrada_desde = 'cierre_cosecha'
     WHERE sede = p_sede AND cerrada_en IS NULL;

    WITH t AS (
        UPDATE fila.turno SET declara_organica = false
         WHERE sede = p_sede AND estado = 'activo' AND declara_organica AND fecha >= v_hoy
        RETURNING id)
    SELECT COALESCE(array_agg(id ORDER BY id), '{}') INTO v_turnos FROM t;
    WITH o AS (
        UPDATE fila.oferta SET organica = false, actualizado_por = v_actor, actualizado_en = now()
         WHERE sede = p_sede AND organica AND estado IN ('pendiente', 'asignada', 'detenida')
           AND temporada >= fila._temporada_oferta()
        RETURNING id)
    SELECT COALESCE(array_agg(id ORDER BY id), '{}') INTO v_ofertas FROM o;

    INSERT INTO fila.cierre_organica (sede, temporada, cerrada_por, cerrada_desde, turnos, ofertas)
    VALUES (p_sede, fila._temporada_oferta(), v_actor, p_desde, v_turnos, v_ofertas)
    RETURNING * INTO v_cierre;

    INSERT INTO fila.evento (turno_id, tipo, actor, detalle)
    SELECT x, 'turno_a_convencional', v_actor, jsonb_build_object('cierre_organica', v_cierre.id)
      FROM unnest(v_turnos) x;
    INSERT INTO fila.evento (oferta_id, tipo, actor, detalle)
    SELECT x, 'oferta_a_convencional', v_actor, jsonb_build_object('cierre_organica', v_cierre.id)
      FROM unnest(v_ofertas) x;
    INSERT INTO fila.evento (tipo, actor, detalle)
    VALUES ('cosecha_organica_cerrada', v_actor,
            jsonb_build_object('sede', p_sede, 'desde', p_desde, 'cierre', v_cierre.id,
                               'turnos', cardinality(v_turnos), 'ofertas', cardinality(v_ofertas)));

    -- Una confirmación y un aviso por productor afectado.
    FOR v_cuit IN
        SELECT clientecuit FROM fila.turno WHERE id = ANY(v_turnos)
        UNION
        SELECT clientecuit FROM fila.oferta WHERE id = ANY(v_ofertas)
    LOOP
        SELECT btrim(razonsocial) INTO v_productor FROM fila.productor WHERE clientecuit = v_cuit;
        INSERT INTO fila.confirmacion (sede, clientecuit, motivo, cierre_id, turnos, detalle)
        VALUES (p_sede, v_cuit, 'cierre_organica', v_cierre.id,
                COALESCE((SELECT array_agg(id ORDER BY fecha, id) FROM fila.turno
                           WHERE id = ANY(v_turnos) AND clientecuit = v_cuit), '{}'),
                'Recibir su uva como convencional desde el cierre de la cosecha orgánica')
        RETURNING * INTO v_conf;
        UPDATE fila.turno SET confirmacion_id = v_conf.id WHERE id = ANY(v_conf.turnos);
        PERFORM fila._avisar_confirmacion(
            v_conf,
            CASE WHEN v_productor IS NOT NULL THEN 'cosecha_organica_cerrada' END,
            CASE WHEN v_productor IS NOT NULL THEN jsonb_build_array(v_productor, v_bodega) END,
            format('Hola, %s. La bodega %s cerró la cosecha de uva orgánica: desde ahora tu uva se recibe '
                   'como convencional, en los mismos días. ¿Estás de acuerdo? Respondé «Confirmo» o «No puedo».',
                   COALESCE(v_productor, 'productor'), v_bodega));
    END LOOP;
    RETURN v_cierre;
END $$;

-- Gestión (perfil Bodega): vuelve a orgánico lo que pasó a convencional con el cierre, si sigue
-- sin descargar y el productor tiene el certificado vigente. Las respuestas pendientes se anulan
-- y los avisos que todavía no salieron no se mandan.
CREATE OR REPLACE FUNCTION fila.reabrir_cosecha_organica(p_sede text, p_actor text)
RETURNS fila.cierre_organica
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v_hoy date := fila._hoy();
    v_actor text := left(btrim(p_actor), 100);
    v_cierre fila.cierre_organica;
    v_confs bigint[];
    v_turnos integer;
    v_ofertas integer;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién reabre la cosecha orgánica' USING ERRCODE = 'P0001';
    END IF;
    UPDATE fila.cierre_organica SET reabierta_en = now(), reabierta_por = v_actor
     WHERE sede = p_sede AND reabierta_en IS NULL
    RETURNING * INTO v_cierre;
    IF v_cierre.id IS NULL THEN
        RAISE EXCEPTION 'la cosecha orgánica de esta bodega no está cerrada' USING ERRCODE = 'P0001';
    END IF;
    UPDATE fila.turno t SET declara_organica = true
     WHERE t.id = ANY(v_cierre.turnos) AND t.estado = 'activo' AND t.fecha >= v_hoy AND NOT t.declara_organica
       AND EXISTS (SELECT 1 FROM fila.productor_organico p
                    WHERE p.clientecuit = t.clientecuit AND (p.vence IS NULL OR p.vence >= t.fecha));
    GET DIAGNOSTICS v_turnos = ROW_COUNT;
    UPDATE fila.oferta o SET organica = true, actualizado_por = v_actor, actualizado_en = now()
     WHERE o.id = ANY(v_cierre.ofertas) AND o.estado <> 'desestimada' AND NOT o.organica
       AND EXISTS (SELECT 1 FROM fila.productor_organico p
                    WHERE p.clientecuit = o.clientecuit AND (p.vence IS NULL OR p.vence >= v_hoy));
    GET DIAGNOSTICS v_ofertas = ROW_COUNT;
    WITH a AS (
        UPDATE fila.confirmacion SET estado = 'anulada'
         WHERE cierre_id = v_cierre.id AND resuelta_en IS NULL AND estado IN ('pendiente', 'no_puede')
        RETURNING id)
    SELECT COALESCE(array_agg(id), '{}') INTO v_confs FROM a;
    PERFORM fila._anular_avisos(
        ARRAY(SELECT id FROM fila.confirmacion WHERE cierre_id = v_cierre.id),
        'no salió: se reabrió la cosecha orgánica');
    INSERT INTO fila.evento (tipo, actor, detalle)
    VALUES ('cosecha_organica_reabierta', v_actor,
            jsonb_build_object('sede', p_sede, 'cierre', v_cierre.id, 'turnos', v_turnos, 'ofertas', v_ofertas,
                               'confirmaciones_anuladas', cardinality(v_confs)));
    RETURN v_cierre;
END $$;


-- ==========================================================================================
-- F1. Día de lluvia
-- ==========================================================================================

CREATE OR REPLACE FUNCTION fila.fijar_parametro_lluvia(p_sede text, p_estrategia text, p_dias integer, p_actor text)
RETURNS fila.parametro_lluvia
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v fila.parametro_lluvia;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién hace el cambio' USING ERRCODE = 'P0001';
    END IF;
    IF p_estrategia IS NULL OR p_estrategia NOT IN ('repartir', 'siguiente_dia') THEN
        RAISE EXCEPTION 'estrategia de lluvia inválida' USING ERRCODE = 'P0001';
    END IF;
    IF p_dias IS NULL OR p_dias NOT BETWEEN 1 AND 30 THEN
        RAISE EXCEPTION 'los días para reubicar tienen que ir de 1 a 30' USING ERRCODE = 'P0001';
    END IF;
    INSERT INTO fila.parametro_lluvia AS p (sede, estrategia, dias_maximos, actualizado_por, actualizado_en)
    VALUES (p_sede, p_estrategia, p_dias, left(btrim(p_actor), 100), now())
    ON CONFLICT (sede) DO UPDATE SET estrategia = EXCLUDED.estrategia, dias_maximos = EXCLUDED.dias_maximos,
        actualizado_por = EXCLUDED.actualizado_por, actualizado_en = now()
    RETURNING * INTO v;
    INSERT INTO fila.evento (tipo, actor, detalle) VALUES ('parametro_lluvia', v.actualizado_por, to_jsonb(v));
    RETURN v;
END $$;

-- Gestión calcula el reparto (Python, con pruebas) y la base lo comprueba antes de guardarlo:
--   * los turnos son exactamente los que hoy siguen sin camiones ese día (si el calendario
--     cambió, hay que volver a calcular);
--   * cada día nuevo es posterior al de lluvia, no es domingo, está dentro de los días hábiles
--     del parámetro y no se pasa de la capacidad (a diferencia de asignar una oferta, acá sí
--     bloquea);
--   * NULL en p_fechas: ese turno no entró en ningún día y se suspende (queda para reasignar).
CREATE OR REPLACE FUNCTION fila.reprogramar_lluvia(
    p_sede text, p_fecha date, p_turnos bigint[], p_fechas date[], p_actor text
) RETURNS fila.reprogramacion
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v_hoy date := fila._hoy();
    v_actor text := left(btrim(p_actor), 100);
    v_par fila.parametro_lluvia;
    v_rep fila.reprogramacion;
    v_conf fila.confirmacion;
    v_movibles bigint[];
    v_dia date;
    v_cap bigint;
    v_res bigint;
    v_suma bigint;
    v_cuit text;
    v_productor text;
    v_bodega text := fila._nombre_bodega(p_sede);
    v_nuevas date[];
    v_ids bigint[];
    i integer;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién reprograma' USING ERRCODE = 'P0001';
    END IF;
    IF p_sede IS NULL OR p_sede !~ '^[a-z0-9_-]{2,30}$' THEN
        RAISE EXCEPTION 'bodega inválida' USING ERRCODE = 'P0001';
    END IF;
    IF p_fecha IS NULL OR p_fecha < v_hoy OR p_fecha > v_hoy + 365 THEN
        RAISE EXCEPTION 'el día de lluvia tiene que ser de hoy en adelante' USING ERRCODE = 'P0001';
    END IF;
    IF p_turnos IS NULL OR cardinality(p_turnos) = 0 OR cardinality(p_turnos) <> COALESCE(cardinality(p_fechas), 0) THEN
        RAISE EXCEPTION 'no hay turnos para mover ese día' USING ERRCODE = 'P0001';
    END IF;
    IF (SELECT count(DISTINCT x) FROM unnest(p_turnos) x) <> cardinality(p_turnos) THEN
        RAISE EXCEPTION 'hay turnos repetidos' USING ERRCODE = 'P0001';
    END IF;
    SELECT * INTO v_par FROM fila.parametro_lluvia WHERE sede = p_sede;
    IF NOT FOUND THEN
        v_par := ROW(p_sede, 'repartir', 6, 'por defecto', now())::fila.parametro_lluvia;
    END IF;

    -- Mismo orden de bloqueo que las reservas (fila.capacidad) y una reprogramación a la vez.
    PERFORM pg_advisory_xact_lock(hashtext('fila.lluvia:' || p_sede));
    PERFORM 1 FROM fila.capacidad WHERE sede = p_sede FOR UPDATE;
    SELECT COALESCE(array_agg(id ORDER BY id), '{}') INTO v_movibles FROM (
        SELECT id FROM fila.turno
         WHERE sede = p_sede AND fecha = p_fecha AND estado = 'activo' AND camiones_usados = 0
         FOR UPDATE) t;
    IF v_movibles <> (SELECT array_agg(x ORDER BY x) FROM unnest(p_turnos) x) THEN
        RAISE EXCEPTION 'el calendario de ese día cambió: volvé a calcular la vista previa' USING ERRCODE = 'P0001';
    END IF;

    FOR i IN 1 .. cardinality(p_fechas) LOOP
        v_dia := p_fechas[i];
        CONTINUE WHEN v_dia IS NULL;
        IF v_dia <= p_fecha OR extract(isodow FROM v_dia) = 7 THEN
            RAISE EXCEPTION 'los días nuevos tienen que ser posteriores al de lluvia y no domingos' USING ERRCODE = 'P0001';
        END IF;
        IF (SELECT count(*) FROM generate_series(p_fecha + 1, v_dia, interval '1 day') d
             WHERE extract(isodow FROM d) <> 7) > v_par.dias_maximos THEN
            RAISE EXCEPTION 'un turno quedó a más de % días hábiles del de lluvia', v_par.dias_maximos USING ERRCODE = 'P0001';
        END IF;
    END LOOP;
    FOR v_dia IN SELECT DISTINCT x FROM unnest(p_fechas) x WHERE x IS NOT NULL LOOP
        SELECT kg_dia INTO v_cap FROM fila.capacidad WHERE sede = p_sede AND fecha = v_dia;
        IF v_cap IS NULL THEN
            SELECT kg_dia INTO v_cap FROM fila.capacidad WHERE sede = p_sede AND fecha IS NULL;
        END IF;
        IF v_cap IS NULL THEN
            RAISE EXCEPTION 'la bodega todavía no definió capacidad para esa sede' USING ERRCODE = 'P0001';
        END IF;
        SELECT COALESCE(sum(camiones::bigint * kg_por_camion), 0) INTO v_res FROM fila.turno
         WHERE sede = p_sede AND fecha = v_dia AND estado = 'activo';
        SELECT COALESCE(sum(t.camiones::bigint * t.kg_por_camion), 0) INTO v_suma
          FROM unnest(p_turnos, p_fechas) AS u(turno, fecha) JOIN fila.turno t ON t.id = u.turno
         WHERE u.fecha = v_dia;
        IF v_res + v_suma > v_cap THEN
            RAISE EXCEPTION 'el % no tiene cupo para esos turnos', fila._dia_largo(v_dia) USING ERRCODE = 'P0001';
        END IF;
    END LOOP;

    INSERT INTO fila.reprogramacion (sede, fecha, estrategia, dias_maximos, creada_por)
    VALUES (p_sede, p_fecha, v_par.estrategia, v_par.dias_maximos, v_actor)
    RETURNING * INTO v_rep;
    INSERT INTO fila.reprogramacion_turno (reprogramacion_id, turno_id, orden, fecha_original, fecha_nueva)
    SELECT v_rep.id, u.turno, u.n, p_fecha, u.fecha
      FROM unnest(p_turnos, p_fechas) WITH ORDINALITY AS u(turno, fecha, n);

    UPDATE fila.turno t SET fecha = r.fecha_nueva
      FROM fila.reprogramacion_turno r
     WHERE r.reprogramacion_id = v_rep.id AND r.turno_id = t.id AND r.fecha_nueva IS NOT NULL;
    UPDATE fila.turno t SET estado = 'cancelado'
      FROM fila.reprogramacion_turno r
     WHERE r.reprogramacion_id = v_rep.id AND r.turno_id = t.id AND r.fecha_nueva IS NULL;
    INSERT INTO fila.evento (turno_id, oferta_id, tipo, actor, motivo, detalle)
    SELECT r.turno_id, t.oferta_id,
           CASE WHEN r.fecha_nueva IS NULL THEN 'turno_suspendido_lluvia' ELSE 'turno_reprogramado_lluvia' END,
           v_actor, 'lluvia',
           jsonb_build_object('reprogramacion', v_rep.id, 'desde', p_fecha, 'hasta', r.fecha_nueva)
      FROM fila.reprogramacion_turno r JOIN fila.turno t ON t.id = r.turno_id
     WHERE r.reprogramacion_id = v_rep.id;
    INSERT INTO fila.evento (tipo, actor, motivo, detalle)
    VALUES ('lluvia_reprogramada', v_actor, 'lluvia',
            jsonb_build_object('sede', p_sede, 'fecha', p_fecha, 'reprogramacion', v_rep.id,
                               'estrategia', v_par.estrategia, 'turnos', cardinality(p_turnos),
                               'sin_lugar', (SELECT count(*) FROM unnest(p_fechas) x WHERE x IS NULL)));

    -- Por productor: los que se movieron confirman el día nuevo; los que no entraron quedan
    -- para reasignar y se les avisa que se suspendió.
    FOR v_cuit IN SELECT DISTINCT t.clientecuit FROM fila.turno t WHERE t.id = ANY(p_turnos) LOOP
        SELECT btrim(razonsocial) INTO v_productor FROM fila.productor WHERE clientecuit = v_cuit;
        SELECT array_agg(r.turno_id ORDER BY r.orden), array_agg(r.fecha_nueva ORDER BY r.orden)
          INTO v_ids, v_nuevas
          FROM fila.reprogramacion_turno r JOIN fila.turno t ON t.id = r.turno_id
         WHERE r.reprogramacion_id = v_rep.id AND t.clientecuit = v_cuit AND r.fecha_nueva IS NOT NULL;
        IF v_ids IS NOT NULL THEN
            INSERT INTO fila.confirmacion (sede, clientecuit, motivo, reprogramacion_id, turnos, detalle)
            VALUES (p_sede, v_cuit, 'lluvia', v_rep.id, v_ids,
                    left(format('Por lluvia, del %s al %s', fila._dia_largo(p_fecha), fila._dias_en_palabras(v_nuevas)), 500))
            RETURNING * INTO v_conf;
            UPDATE fila.turno SET confirmacion_id = v_conf.id WHERE id = ANY(v_ids);
            PERFORM fila._avisar_confirmacion(
                v_conf,
                CASE WHEN v_productor IS NOT NULL THEN 'turno_reprogramado_lluvia' END,
                CASE WHEN v_productor IS NOT NULL THEN jsonb_build_array(
                    v_productor, v_bodega, fila._dia_largo(p_fecha), fila._dias_en_palabras(v_nuevas)) END,
                format('Hola, %s. Por la lluvia, la bodega %s pasó tus camiones del %s al %s. '
                       '¿Podés venir? Respondé «Confirmo» o «No puedo».',
                       COALESCE(v_productor, 'productor'), v_bodega, fila._dia_largo(p_fecha),
                       fila._dias_en_palabras(v_nuevas)));
        END IF;
        SELECT array_agg(r.turno_id ORDER BY r.orden) INTO v_ids
          FROM fila.reprogramacion_turno r JOIN fila.turno t ON t.id = r.turno_id
         WHERE r.reprogramacion_id = v_rep.id AND t.clientecuit = v_cuit AND r.fecha_nueva IS NULL;
        IF v_ids IS NOT NULL THEN
            INSERT INTO fila.confirmacion (sede, clientecuit, motivo, reprogramacion_id, turnos, detalle, estado)
            VALUES (p_sede, v_cuit, 'lluvia', v_rep.id, v_ids,
                    format('Por lluvia, el %s no entró en ningún día: hay que reasignarlo', fila._dia_largo(p_fecha)),
                    'sin_lugar')
            RETURNING * INTO v_conf;
            UPDATE fila.turno SET confirmacion_id = v_conf.id WHERE id = ANY(v_ids);
            PERFORM fila._avisar_confirmacion(
                v_conf,
                CASE WHEN v_productor IS NOT NULL THEN 'turno_suspendido_lluvia' END,
                CASE WHEN v_productor IS NOT NULL THEN jsonb_build_array(v_productor, v_bodega, fila._dia_largo(p_fecha)) END,
                format('Hola, %s. Por la lluvia, la bodega %s suspendió tus camiones del %s y en los próximos días '
                       'no hay lugar. La bodega te va a avisar el día nuevo.',
                       COALESCE(v_productor, 'productor'), v_bodega, fila._dia_largo(p_fecha)));
        END IF;
    END LOOP;
    RETURN v_rep;
END $$;

-- Deshace la última reprogramación por lluvia de una bodega, sólo si no llegó ningún camión de
-- los turnos movidos y el día de lluvia no pasó. Vuelve cada turno a su día (sin mirar la
-- capacidad: es como estaba), anula las respuestas y no manda los avisos que no salieron; a
-- quien ya le llegó el aviso se le avisa que queda como antes.
CREATE OR REPLACE FUNCTION fila.deshacer_lluvia(p_id bigint, p_actor text)
RETURNS fila.reprogramacion
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v_actor text := left(btrim(p_actor), 100);
    v_rep fila.reprogramacion;
    v_conf fila.confirmacion;
    v_productor text;
    v_bodega text;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién deshace' USING ERRCODE = 'P0001';
    END IF;
    SELECT * INTO v_rep FROM fila.reprogramacion WHERE id = p_id FOR UPDATE;
    IF v_rep.id IS NULL OR v_rep.deshecha_en IS NOT NULL THEN
        RAISE EXCEPTION 'esa reprogramación no existe o ya se deshizo' USING ERRCODE = 'P0001';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtext('fila.lluvia:' || v_rep.sede));
    IF EXISTS (SELECT 1 FROM fila.reprogramacion
                WHERE sede = v_rep.sede AND deshecha_en IS NULL AND id > v_rep.id) THEN
        RAISE EXCEPTION 'sólo se puede deshacer la última reprogramación por lluvia' USING ERRCODE = 'P0001';
    END IF;
    IF v_rep.fecha < fila._hoy() THEN
        RAISE EXCEPTION 'el día de lluvia ya pasó: no se puede deshacer' USING ERRCODE = 'P0001';
    END IF;
    PERFORM 1 FROM fila.turno t JOIN fila.reprogramacion_turno r ON r.turno_id = t.id
     WHERE r.reprogramacion_id = v_rep.id FOR UPDATE OF t;
    IF EXISTS (SELECT 1 FROM fila.turno t JOIN fila.reprogramacion_turno r ON r.turno_id = t.id
                WHERE r.reprogramacion_id = v_rep.id AND t.camiones_usados > 0) THEN
        RAISE EXCEPTION 'ya llegaron camiones de un turno movido: no se puede deshacer' USING ERRCODE = 'P0001';
    END IF;

    UPDATE fila.turno t SET fecha = r.fecha_original
      FROM fila.reprogramacion_turno r
     WHERE r.reprogramacion_id = v_rep.id AND r.turno_id = t.id AND r.fecha_nueva IS NOT NULL
       AND t.estado = 'activo' AND t.fecha = r.fecha_nueva;
    -- Un turno suspendido que la bodega ya reasignó (lo marcó resuelto) no vuelve.
    UPDATE fila.turno t SET estado = 'activo', fecha = r.fecha_original
      FROM fila.reprogramacion_turno r
     WHERE r.reprogramacion_id = v_rep.id AND r.turno_id = t.id AND r.fecha_nueva IS NULL
       AND t.estado = 'cancelado'
       AND NOT EXISTS (SELECT 1 FROM fila.confirmacion c
                        WHERE c.reprogramacion_id = v_rep.id AND r.turno_id = ANY(c.turnos)
                          AND c.resuelta_en IS NOT NULL);
    INSERT INTO fila.evento (turno_id, tipo, actor, motivo, detalle)
    SELECT r.turno_id, 'turno_lluvia_deshecho', v_actor, 'lluvia',
           jsonb_build_object('reprogramacion', v_rep.id, 'vuelve_a', r.fecha_original)
      FROM fila.reprogramacion_turno r WHERE r.reprogramacion_id = v_rep.id;

    UPDATE fila.reprogramacion SET deshecha_en = now(), deshecha_por = v_actor
     WHERE id = v_rep.id RETURNING * INTO v_rep;
    INSERT INTO fila.evento (tipo, actor, motivo, detalle)
    VALUES ('lluvia_deshecha', v_actor, 'lluvia',
            jsonb_build_object('sede', v_rep.sede, 'fecha', v_rep.fecha, 'reprogramacion', v_rep.id));

    PERFORM fila._anular_avisos(
        ARRAY(SELECT id FROM fila.confirmacion WHERE reprogramacion_id = v_rep.id),
        'no salió: se deshizo la reprogramación por lluvia');
    -- A quien ya le llegó el aviso del cambio, que vuelve a su día.
    v_bodega := fila._nombre_bodega(v_rep.sede);
    FOR v_conf IN SELECT * FROM fila.confirmacion WHERE reprogramacion_id = v_rep.id LOOP
        SELECT btrim(razonsocial) INTO v_productor FROM fila.productor WHERE clientecuit = v_conf.clientecuit;
        INSERT INTO fila.aviso_productor (telefono, texto, plantilla, parametros, confirmacion_id)
        SELECT DISTINCT a.telefono,
               format('Hola, %s. La bodega %s dejó sin efecto el cambio por lluvia: tus camiones vuelven al %s. '
                      'Lo ves en «Mis turnos».', COALESCE(v_productor, 'productor'), v_bodega,
                      fila._dia_largo(v_rep.fecha)),
               CASE WHEN v_productor IS NOT NULL THEN 'reprogramacion_anulada' END,
               CASE WHEN v_productor IS NOT NULL THEN
                   jsonb_build_array(v_productor, v_bodega, fila._dia_largo(v_rep.fecha)) END,
               v_conf.id
          FROM fila.aviso_productor a
         WHERE a.confirmacion_id = v_conf.id AND a.enviado_en IS NOT NULL;
    END LOOP;
    UPDATE fila.confirmacion SET estado = 'anulada'
     WHERE reprogramacion_id = v_rep.id AND estado <> 'anulada';
    RETURN v_rep;
END $$;


-- ==========================================================================================
-- F2. Respuesta del productor y lista para reasignar
-- ==========================================================================================

-- Confirmaciones sin contestar que puede responder este celular (la más nueva primero).
CREATE OR REPLACE FUNCTION fila.bot_confirmaciones_pendientes(p_telefono text)
RETURNS TABLE (id bigint, sede text, motivo text, detalle text, productor text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    SELECT c.id, c.sede, c.motivo, c.detalle, COALESCE(btrim(p.razonsocial), c.clientecuit)
      FROM fila.confirmacion c
      LEFT JOIN fila.productor p ON p.clientecuit = c.clientecuit
     WHERE c.estado = 'pendiente'
       AND c.creado_en > now() - interval '30 days'
       AND EXISTS (SELECT 1 FROM consulta.telefono_productor tp
                    WHERE tp.telefono = p_telefono AND tp.clientecuit = c.clientecuit AND tp.activo
                      AND tp.tareas && ARRAY['pedir_turnos', 'ver_informes'])
     ORDER BY c.creado_en DESC, c.id DESC
     LIMIT 10;
$$;

-- El productor contesta «Confirmo» o «No puedo». Puede cambiar de opinión mientras la bodega no
-- lo haya resuelto. Sólo un celular activo del productor (con pedir turnos o ver informes).
-- Devuelve el estado final; 'inexistente' si ese celular no puede contestar esa confirmación.
CREATE OR REPLACE FUNCTION fila.bot_responder_confirmacion(p_telefono text, p_id bigint, p_confirma boolean)
RETURNS TABLE (estado text, motivo text, sede text, detalle text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v fila.confirmacion;
BEGIN
    SELECT * INTO v FROM fila.confirmacion c WHERE c.id = p_id FOR UPDATE;
    IF v.id IS NULL OR p_confirma IS NULL OR NOT EXISTS (
        SELECT 1 FROM consulta.telefono_productor tp
         WHERE tp.telefono = p_telefono AND tp.clientecuit = v.clientecuit AND tp.activo
           AND tp.tareas && ARRAY['pedir_turnos', 'ver_informes']) THEN
        RETURN QUERY SELECT 'inexistente'::text, NULL::text, NULL::text, NULL::text;
        RETURN;
    END IF;
    IF v.estado NOT IN ('pendiente', 'confirmado', 'no_puede') OR v.resuelta_en IS NOT NULL THEN
        RETURN QUERY SELECT v.estado, v.motivo, v.sede, v.detalle;
        RETURN;
    END IF;
    UPDATE fila.confirmacion c
       SET estado = CASE WHEN p_confirma THEN 'confirmado' ELSE 'no_puede' END,
           respondido_por = 'whatsapp:' || p_telefono, respondido_en = now()
     WHERE c.id = v.id RETURNING * INTO v;
    INSERT INTO fila.evento (tipo, actor, detalle)
    VALUES ('confirmacion_respondida', 'whatsapp:' || p_telefono,
            jsonb_build_object('confirmacion', v.id, 'estado', v.estado, 'sede', v.sede, 'motivo', v.motivo));
    RETURN QUERY SELECT v.estado, v.motivo, v.sede, v.detalle;
END $$;

-- Gestión: la bodega ya reasignó a un productor que no puede (o un turno sin lugar).
CREATE OR REPLACE FUNCTION fila.resolver_confirmacion(p_id bigint, p_actor text)
RETURNS fila.confirmacion
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v fila.confirmacion;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién lo resuelve' USING ERRCODE = 'P0001';
    END IF;
    UPDATE fila.confirmacion SET resuelta_en = now(), resuelta_por = left(btrim(p_actor), 100)
     WHERE id = p_id AND resuelta_en IS NULL AND estado IN ('no_puede', 'sin_lugar')
    RETURNING * INTO v;
    IF v.id IS NULL THEN
        RAISE EXCEPTION 'no hay nada para resolver en esa respuesta' USING ERRCODE = 'P0001';
    END IF;
    INSERT INTO fila.evento (tipo, actor, detalle)
    VALUES ('confirmacion_resuelta', v.resuelta_por, jsonb_build_object('confirmacion', v.id, 'sede', v.sede));
    RETURN v;
END $$;


-- ==========================================================================================
-- Cola de avisos
-- ==========================================================================================

-- Igual que en 050, y además el número de confirmación: el worker arma con él los botones
-- «Confirmo» / «No puedo». Cambia lo que devuelve: se recrea.
DROP FUNCTION IF EXISTS fila.tomar_avisos(integer);
CREATE FUNCTION fila.tomar_avisos(p_lote integer)
RETURNS TABLE (id bigint, telefono text, texto text, plantilla text, parametros jsonb, confirmacion_id bigint)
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
        RETURNING a.id, a.telefono, a.texto, a.plantilla, a.parametros, a.confirmacion_id)
    SELECT t.id, t.telefono, t.texto, t.plantilla, t.parametros, t.confirmacion_id FROM tomados t;
END $$;

-- Igual que en 050; el tope de 60 por hora cuenta sólo los avisos internos de mosto (tampoco los
-- de lluvia ni los del cierre de la orgánica, que van sin oferta).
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
         WHERE oferta_id IS NULL AND viaje_id IS NULL AND confirmacion_id IS NULL
           AND creado_en > now() - interval '1 hour') >= 60 THEN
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


-- ==========================================================================================
-- Permisos
-- ==========================================================================================

REVOKE ALL ON FUNCTION fila._hoy(), fila._nombre_bodega(text), fila._dias_en_palabras(date[]),
    fila.cosecha_organica_cerrada(text), fila._avisar_confirmacion(fila.confirmacion, text, jsonb, text),
    fila._anular_avisos(bigint[], text), fila._organica_cerrada_a_convencional(),
    fila.estado_organica(text, timestamptz), fila._puede_operar_sesion(text, text),
    fila.cerrar_cosecha_organica(text, text, text), fila.reabrir_cosecha_organica(text, text),
    fila.fijar_parametro_lluvia(text, text, integer, text),
    fila.reprogramar_lluvia(text, date, bigint[], date[], text), fila.deshacer_lluvia(bigint, text),
    fila.bot_confirmaciones_pendientes(text), fila.bot_responder_confirmacion(text, bigint, boolean),
    fila.resolver_confirmacion(bigint, text), fila.tomar_avisos(integer)
    FROM PUBLIC;

-- Consola de la guardia: estado de la orgánica y cierre de la cosecha.
GRANT SELECT ON fila.cierre_organica TO fila_guardia;
GRANT EXECUTE ON FUNCTION fila.estado_organica(text, timestamptz), fila.cerrar_cosecha_organica(text, text, text)
    TO fila_guardia;
-- La consola del ticket (fila_publico) lee la fila con leer_ticket (SECURITY DEFINER): sin cambios.

-- Gestión (rol gestion_tablero): ve todo, cambia sólo con las funciones.
GRANT SELECT ON fila.parametro_lluvia, fila.cierre_organica, fila.reprogramacion, fila.reprogramacion_turno,
    fila.confirmacion TO gestion_tablero;
GRANT SELECT (confirmacion_id, plantilla) ON fila.aviso_productor TO gestion_tablero;
-- La pregunta antes de cerrar cuenta las ofertas de la temporada como lo hace la base.
GRANT EXECUTE ON FUNCTION fila._temporada_oferta() TO gestion_tablero;
GRANT EXECUTE ON FUNCTION fila.estado_organica(text, timestamptz), fila.cosecha_organica_cerrada(text),
    fila.cerrar_cosecha_organica(text, text, text), fila.reabrir_cosecha_organica(text, text),
    fila.fijar_parametro_lluvia(text, text, integer, text),
    fila.reprogramar_lluvia(text, date, bigint[], date[], text), fila.deshacer_lluvia(bigint, text),
    fila.resolver_confirmacion(bigint, text)
    TO gestion_tablero;

-- Bot: avisos, respuestas y si la orgánica de una bodega está cerrada (para la oferta).
GRANT EXECUTE ON FUNCTION fila.tomar_avisos(integer), fila.cosecha_organica_cerrada(text),
    fila.bot_confirmaciones_pendientes(text), fila.bot_responder_confirmacion(text, bigint, boolean)
    TO consulta_bot;

COMMIT;
